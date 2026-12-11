"""Catalog input: a Matrixify Products export (CSV), of the whole store or of the brand's vendors.

Contract (Matrixify runs the saved export preset EXPORT_PRESET, the whole store with no vendor filter, every night;
the colleague uses that morning's file and makes a fresh one only after a same-day import. BRAND_PRESET holds Maison
Margiela and MM6 only, and is faster for them):
UTF-8 with BOM; one row per variant; `Top Row` = true on a product's first row,
and product-level fields are filled only there, so they are forward-filled by ID.
Required columns are listed in REQUIRED, and a missing one fails the load naming
the column and its Matrixify column group (GROUP), and says to make the export
again with the preset rather than pick columns by hand. The product-level join key is
`Metafield: my_fields.manufacture_code [single_line_text_field]`. The season and
`Variant Inventory Qty` are required because finalize's rollback restores the
season from this export and its cost restatement counts available units from it.

Variant-level metafields are NOT in the export, which is why the MERGE upload
never emits a variant-metafield column for an existing variant (a blank cell
clears the field on import).

A run reads only the products of its brand config's vendor (load(path, vendor)), so a whole-store export drafts
exactly like a brand-only one: another brand's product never matches a code, votes on a colour, lends a size run or
offers a season. Every SKU and handle in the export still counts as taken, so a new one is checked against them all.
An export with no live product of the vendor is refused (VendorError): a draft from it would make every line NEW.
"""
import csv
import collections
import re

from .brand import SEASON as SPELLING
from .util import code_match, norm_code, norm_size, money, title_colour

MCODE = "Metafield: my_fields.manufacture_code [single_line_text_field]"
MADE_IN = "Metafield: custom.made_in [single_line_text_field]"
SEASON = "Metafield: custom.product_season [single_line_text_field]"
NEW_SALE = "Metafield: custom.new_sale [single_line_text_field]"
AVAILABLE = "Variant Inventory Qty"
EXPORT_PRESET = "OC catalog: whole store"   # every brand; Matrixify runs it every night
BRAND_PRESET = "OC catalog: Margiela + MM6"
VENDOR_CHECK = "Catalog export holds the brand's live products"

# Each required column and the column group of the Matrixify Products export it is ticked in.
GROUP = {
    **dict.fromkeys(["ID", "Handle", "Title", "Vendor", "Type", "Tags", "Status", "Top Row"], "Basic Columns"),
    **dict.fromkeys(["Variant ID", "Option1 Name", "Option1 Value", "Option2 Name", "Option2 Value", "Variant SKU",
                     "Variant Price", "Variant Compare At Price", AVAILABLE], "Inventory / Variants"),
    "Variant Cost": "Variant Cost",
    MCODE: "Metafields",
    SEASON: "Metafields",
}
REQUIRED = list(GROUP)

PRODUCT_FIELDS = ["Created At", "Handle", "Title", "Body HTML", "Vendor", "Type", "Tags", "Status",
                  "Option1 Name", "Option2 Name", MCODE, MADE_IN, SEASON, NEW_SALE,
                  "Metafield: title_tag [string]", "Metafield: custom.sub_category [single_line_text_field]",
                  "Metafield: custom.local_market_price [single_line_text_field]"]


class CatalogError(Exception):
    pass


class VendorError(CatalogError):
    pass


def vendor_key(vendor):
    """A Vendor as the catalog compares it: free text in the export and in a brand config, so case and spacing don't
    count."""
    return " ".join(str(vendor or "").split()).casefold()


def offered_seasons(values):
    """The seasons a run may be picked for, newest first: every custom.product_season value in the store's own
    spelling (S/S 26, F/W 26; not PSSS99 or SS27) among `values`, and the two seasons after the newest of them, so an
    order for a season no product of the brand carries yet can be picked. Never a typed season. [] for none."""
    have = {str(v).strip() for v in values if v is not None and SPELLING.fullmatch(str(v).strip())}
    if not have:
        return []

    def key(s):
        half, yy = SPELLING.fullmatch(s).groups()
        return int(yy), half == "F/W"
    yy, fw = key(max(have, key=key))
    after = [f"S/S {yy + 1:02d}", f"F/W {yy + 1:02d}"] if fw else [f"F/W {yy:02d}", f"S/S {yy + 1:02d}"]
    return sorted(have | {s for s in after if SPELLING.fullmatch(s)}, key=key, reverse=True)


class Catalog:
    def __init__(self, products, path=None, skus=(), handles=()):
        self.products = products          # id -> product dict (with "variants")
        self.path = path
        self.by_code = collections.defaultdict(list)
        for p in products.values():
            if p["code"]:
                self.by_code[p["code"]].append(p)
        self.skus = {v["sku"] for p in products.values() for v in p["variants"] if v["sku"]} | set(skus)
        self.handles = {p["handle"] for p in products.values()} | set(handles)
        self.seasons = {p.get("season") for p in products.values()}

    def offered_seasons(self):
        return offered_seasons(self.seasons)

    # ---- matching -----------------------------------------------------------
    def match(self, code, ignore="", gender=None, pid=None):
        """Live product for a join key. Returns (product | None, note, candidates).

        ARCHIVED twins are dropped. Two or more non-archived products on one key
        is a hard failure: the caller must not pick one, with one exception. A
        unisex style live once as a MEN and once as a WOMEN product (gender_twins)
        gives the listing of `gender` (the order's), or the one whose ID is `pid`
        (a PO row's), with a note starting TWIN that names the other listing
        (Colwyn, 2026-11-13: the units go to the order's gender; never split).

        `ignore` is a brand's match_ignore (e.g. "-_ "): those characters are left out of both codes, so
        "ZZ-0001 A1" matches a live "ZZ0001 A1" (codes compare upper-cased). The caller writes the live
        product's own code. Two or more catalog codes that are then equal, of non-archived products, is
        AMBIGUOUS: neither is picked. Without `ignore` a code matches only as written.
        """
        if ignore:
            cands, note = self._loose(code, ignore)
            if note:
                return None, note, cands
        else:
            cands = self.by_code.get(norm_code(code), [])
        live = [p for p in cands if p["status"].upper() != "ARCHIVED"]
        if len(live) == 1:
            note = "" if len(cands) == 1 else f"dropped {len(cands) - 1} ARCHIVED twin(s)"
            return live[0], note, cands
        if len(live) > 1:
            twins = gender_twins(live)
            pick = None if twins is None else next((p for p in live if p["id"] == str(pid or "").strip()), None) \
                if pid else twins.get(gender)
            if pick is not None:
                other = next(p for p in live if p is not pick)
                return pick, f"{TWIN}: also live as {other['id']} {other['type']} ({other['title']})", cands
            return None, "AMBIGUOUS: " + ", ".join(f"{p['id']} {p['status']} {p['title']}" for p in live) + (
                f"; a gender twin, and the order's gender {gender} is neither" if twins else ""), cands
        if cands:
            return None, "only ARCHIVED products carry this code", cands
        return None, "", cands

    def _loose(self, code, ignore):
        """(products, note): every catalog code equal to `code` once the `ignore` characters are left out."""
        def key(c):
            return code_match(c, ignore)
        if getattr(self, "_loose_ix", (None,))[0] != ignore:
            ix = collections.defaultdict(list)
            for c in self.by_code:
                ix[key(c)].append(c)
            self._loose_ix = (ignore, ix)
        codes = self._loose_ix[1].get(key(code), [])
        live = [c for c in codes if any(p["status"].upper() != "ARCHIVED" for p in self.by_code[c])] or codes
        cands = [p for c in codes for p in self.by_code[c]]
        if len(live) > 1:
            return cands, (f"AMBIGUOUS: the catalog codes {' and '.join(sorted(live))} are both {norm_code(code)} once "
                           f"{ignore!r} is left out; fix the store's codes, nothing is picked")
        return cands, ""

    def style_family(self, prefix, exclude_archived=False):
        out = []
        for code, ps in self.by_code.items():
            if code.startswith(prefix):
                out.extend(p for p in ps if not (exclude_archived and p["status"].upper() == "ARCHIVED"))
        return out

    def max_sku_number(self, prefix):
        best = 0
        pat = re.compile(re.escape(prefix) + r"(\d+)$")
        for s in self.skus:
            m = pat.match(s)
            if m:
                best = max(best, int(m.group(1)))
        return best


TWIN = "TWIN"


def row_id(value):
    """A PO row's ID cell as the catalog keys products ('8123.0' read back from a sheet is '8123'); '' for none."""
    s = str(value if value is not None else "").strip()
    return s[:-2] if s.endswith(".0") and s[:-2].isdigit() else s


def gender_twins(live):
    """{"MEN": product, "WOMEN": product} when `live` is one unisex style listed once per gender: two products whose
    Types start MEN and WOMEN, created on the same day (a department twin is one intake split in two; a re-buy
    created in another season is not one). Else None."""
    if len(live) != 2:
        return None
    by = {(p["type"].split(" ", 1)[0] or "").upper(): p for p in live}
    days = {p["created_key"] // 10 ** 6 for p in live}
    return by if set(by) == {"MEN", "WOMEN"} and len(days) == 1 and 0 not in days else None


def _size_and_colour(names, values):
    size = colour = None
    for n, v in zip(names, values):
        n = (n or "").strip().lower()
        if n == "size":
            size = v
        elif n in ("colour", "color"):
            colour = v
    return size, colour


def load(path, vendor=None):
    """The export at `path`, as read()."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return read(fh, vendor, path)


def read(fh, vendor=None, path=None):
    """A catalog export, read row by row (a whole-store export is never held whole). With `vendor`, a brand config's,
    only that vendor's products are kept, and every SKU and handle in the export is taken; none of them live is a
    VendorError."""
    reader = csv.DictReader(fh)
    missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
    if missing:
        raise CatalogError(
                "catalog export is missing columns: "
                + "; ".join(f"'{c}' (Matrixify Products export, {GROUP[c]} group)" for c in missing)
                + f'. Make the export again in Matrixify with the preset "{EXPORT_PRESET}". If that preset is '
                  "not there, ask Colwyn.")
    want = None if vendor is None else vendor_key(vendor)
    products, mine, skus, handles, held = {}, {}, set(), set(), set()
    cur = {}
    for r in reader:
        pid = r["ID"].strip()
        if not pid:
            raise CatalogError(
                "This catalog export has a row with no product ID, so the file was changed after Matrixify made it, "
                "for example opened and saved again in Excel or another spreadsheet app. Download the export again "
                "from Matrixify and keep it exactly as it downloads. If that is not possible, ask Colwyn.")
        skus.add(r["Variant SKU"].strip())
        if r.get("Top Row", "").strip().lower() == "true" or pid not in mine:
            cur = {k: r.get(k, "") for k in PRODUCT_FIELDS}
            handles.add(cur["Handle"].strip())
            mine.setdefault(pid, want is None or vendor_key(cur["Vendor"]) == want)
            if not mine[pid]:
                held.add(cur["Vendor"].strip())
                continue
            p = products.setdefault(pid, dict(
                id=pid, handle=cur["Handle"].strip(), title=cur["Title"].strip(),
                vendor=cur["Vendor"].strip(), type=cur["Type"].strip(),
                tags=cur["Tags"], status=cur["Status"].strip(), body=cur.get("Body HTML", ""),
                code=norm_code(cur[MCODE]), raw_code=cur[MCODE],
                made_in=(cur.get(MADE_IN) or "").strip(),
                season=(cur.get(SEASON) or "").strip(),
                new_sale=(cur.get(NEW_SALE) or "").strip(),
                option_names=[cur["Option1 Name"].strip(), cur["Option2 Name"].strip()],
                created_key=int(re.sub(r"\D", "", (cur.get("Created At") or "")[:19]) or 0),
                variants=[]))
        if not mine[pid]:
            continue
        p = products[pid]
        names = [r["Option1 Name"] or p["option_names"][0], r["Option2 Name"] or p["option_names"][1]]
        size, colour = _size_and_colour(names, [r["Option1 Value"], r["Option2 Value"]])
        p["variants"].append(dict(
            variant_id=r["Variant ID"].strip(), sku=r["Variant SKU"].strip(),
            barcode=(r.get("Variant Barcodes") or r.get("Variant Barcode") or "").strip(),
            option1=r["Option1 Value"], option2=r["Option2 Value"],
            size=norm_size(size) if size is not None else "", colour=colour,
            price=money(r["Variant Price"]), compare_at=money(r["Variant Compare At Price"]),
            cost=money(r["Variant Cost"]), available=money(r[AVAILABLE]) or 0,
            country=(r.get("Variant Country of Origin") or "").strip(),
            hs=(r.get("Variant HS Code") or "").strip()))
    for p in products.values():
        p["stem"], p["title_colour"] = title_colour(p["title"])
        p["colour_family"] = collections.Counter(v["colour"] for v in p["variants"] if v["colour"]).most_common(1)[0][0] \
            if any(v["colour"] for v in p["variants"]) else None
        p["countries"] = collections.Counter(v["country"] for v in p["variants"] if v["country"])
    if want is not None and all(p["status"].upper() == "ARCHIVED" for p in products.values()):
        raise VendorError(no_vendor(vendor, held))
    return Catalog(products, path, skus - {""}, handles)


def no_vendor(vendor, held):
    """Why an export with no live product of `vendor` is refused, and the export to make instead."""
    held = sorted(v for v in held if v)
    return (f"This catalog export holds no live product of {vendor}, the brand picked"
            + (f" (it holds {', '.join(held[:3])}{' and others' if len(held) > 3 else ''})" if held else "")
            + ". A draft from it would make every line NEW, beside the brand's live products. Use this morning's "
              f'"{EXPORT_PRESET}" export from Matrixify\'s All Jobs: it runs every night and holds every brand. If it '
              "is not there, ask Colwyn.")
