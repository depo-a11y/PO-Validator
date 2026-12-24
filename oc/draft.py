"""`oc draft`: OC + catalog (+ history, optional cart) -> a PO buy sheet draft.

Carryover lines (join key found on one live product) become MERGE rows carrying
the live ID, Handle, SKU, Title, Type and price; a size the live product lacks
becomes a MERGE row with a new SKU. Everything else is drafted as NEW rows.
Every drafted cell carries a source for the Review sheet.

A cart (oc.cart.load) supplies colour words, colour family, composition, made in,
gender and subcategory, matched on the full join key. Quantities and prices are
always the OC's; a cart wholesale that differs is reported, never used.
"""
import collections

from .brand import code_or_none, flag_reason, is_placeholder, norm_colour, unsure
from .catalog import TWIN, vendor_key
from . import cartorder, housestyle
from . import describe
from . import orderexport
from .poxlsx import PO_HEADER, CODE, MADE_IN, SEASON, NEW_SALE, COST_PRICE, TITLE_TAG, FLAG_COL, OC_LINE, review_row, \
    col_letter
from .resolve import Resolver, COLOUR, AMBER, GREEN, AI_OC, AI_NEW_SIZE, OFF_RUN, UNKNOWN_SIZE, NO_RRP, split_code, worse

PRICE_CHECK = "Every NEW row has a retail price"
SPELLED_CHECK = "NEW codes in the store's spelling of a style the OC misprints (export_styles)"
from .util import norm_code, norm_size, sort_sizes, size_key, size_system, fmt_money, cost_currency, slug, store_sizes, \
    size_clashes, one_name_per_size, size_alias, title_colour
from .brand import GENDERS, prefix_mark, season_order
import re   # noqa: E402 (printed_season)

PRICE_COL = col_letter(PO_HEADER, "Variant Price")
SIZE_NAMES_CHECK = "Each size has one name per product"
# Identifiers an OC line may carry per size (the sheet reader's ean / hs_code) and the PO column each fills on NEW rows.
ID_COLS = (("Variant Metafield: Variant.gtin [single_line_text_field]", "ean", "EAN"),
           ("Variant Metafield: HS Code", "hs_code", "HS code"))


def _live_size_names(R, code, vendor):
    """The store's size names a NEW product may take: its live same-fabric, then same-style siblings' ({name: the
    sibling}), and the brand-wide count of live products carrying each name, for a rename only a clear majority
    supports. A product's Type is no guide: one live dress in IT sizes renamed four bare-sized ones (2026-11-13)."""
    sib = []
    for level in ("fabric", "style"):
        names = {}
        for p in R.siblings(code, level):
            if p["status"].upper() != "ARCHIVED":
                for v in p["variants"]:
                    if v["size"]:
                        names.setdefault(v["size"], f"live sibling {p['title']}")
        sib.append(names)
    return sib, _brand_sizes(R, vendor)


def _brand_sizes(R, vendor):
    """{size name: live products of the brand carrying it}."""
    counts = collections.Counter()
    for p in R.cat.products.values():
        if p["status"].upper() != "ARCHIVED" and vendor_key(p.get("vendor")) == vendor_key(vendor):
            counts.update({v["size"] for v in p["variants"] if v["size"]})
    return counts


UNKNOWN_SIZE_CHECK = "Every ordered size is a size name the brand uses"


def _unknown_size(size, names):
    """True for a size no live product of the brand carries under any name of that size (size_alias): the store
    already uses SM, 39/40, C1, 25H and ONE, so a name outside every size system is no sign of trouble on its own.
    A brand with no live product (its first season) falls back to that test: T.36 and 37⅓ are in no size system."""
    if names:
        return size_alias(size) not in {size_alias(n) for n in names}
    return size_system(size_alias(size)) is None


def _to_store_sizes(l, known, size_map, quorum=None):
    """l's ordered sizes under the store's names (store_sizes; why each was renamed in l["size_notes"]), with each
    identifier printed per size (ID_COLS) moved onto the name its size took and the printed names it came from in
    l["id_printed"] ({(field, store size): [printed sizes]}). A store size that two printed sizes with different
    identifiers became gets none (None)."""
    l["id_printed"] = {}
    for _, field, _ in ID_COLS:
        if l.get(field):
            ids = {}
            for s, x in l[field].items():
                t = next(iter(store_sizes({s: 0}, known, size_map, quorum)[0]))
                ids[t] = x if ids.get(t, x) == x else None
                l["id_printed"].setdefault((field, t), []).append(norm_size(s))
            l[field] = ids
    l["sizes_norm"], l["size_notes"] = store_sizes(l["sizes_norm"], known, size_map, quorum)
    for s, why in (l.get("scaled") or {}).items():
        if s in l["size_notes"]:
            l["size_notes"][s] = f"{why}; {l['size_notes'][s]}"
        elif s in l["sizes_norm"]:
            l["size_notes"][s] = why


def oc_lines(docs, brand=None):
    """One dict per OC line, keyed by `code`: the store's manufacture_code by the brand's join_key. A line the tool
    must not place carries `flag` (the reason, for a FLAG row): a line with no style printed (its code blank), a
    placeholder style (placeholder_codes, its code blank)
    or a line the config's flag_lines names, or a line with no colour where the join_key needs a colour code. A line
    whose colour colour_codes lacks carries `unmapped` (the colour) and the code '' until place_unmapped joins it by
    join_key_alt or flags it. An EAN printed once for a whole line is no size's GTIN: it is left out (`ean_line`)."""
    out = []
    for d in docs:
        for l in d["lines"]:
            code = code_or_none(brand, l["style"], l["fabric"], l["colour"])
            alt = (brand or {}).get("join_key_alt")
            style_alt = l.get("style_alt") or ((brand or {}).get("export_styles") or {}).get(norm_code(l["style"] or ""))
            code_alt = code_or_none(brand, l["style"], l["fabric"], l["colour"], alt, style_alt) if alt else None
            spelled = code_or_none(brand, style_alt, l["fabric"], l["colour"]) if style_alt and not l.get("style_alt") \
                else None   # the join_key over the style export_styles names: the store's spelling of a misprint
            sizes = {}
            for s, q in l["sizes"].items():
                sizes[norm_size(s)] = sizes.get(norm_size(s), 0) + q
            row = dict(l, code=code or "", code_alt=code_alt, export_code=code_alt if spelled and spelled == code_alt
                       else None, doc=d["doc"], collection=d["collection"],
                       gender=l.get("gender") or d.get("gender"), sizes_norm=sizes, gender_from=_gender_from(l, d))
            if row.get("hs_code") is not None and not isinstance(row["hs_code"], dict):   # one per line (thugclub,
                row["hs_code"] = {s: row["hs_code"] for s in l["sizes"]}                  # admilano): every size's
            if row.get("ean") is not None and not isinstance(row["ean"], dict):
                row["ean_line"], row["ean"] = row["ean"], None
            if not str(l["style"] or "").strip():
                row.update(code="", flag="no style code printed: write the store's manufacture code")
            elif is_placeholder(brand, l["style"]):
                row.update(code="", flag=f"style printed as {norm_code(l['style'])}, a placeholder (placeholder_codes): "
                                         "write the store's manufacture code")
            elif flag_reason(brand, row, (code, code_alt)):
                row["flag"] = flag_reason(brand, row, (code, code_alt))
            elif code is None and not str(l["colour"] or "").strip():
                row["flag"] = "no colour printed, and the join_key needs a colour code: write the code"
            elif code is None:
                row["unmapped"] = str(l["colour"])
            out.append(row)
            _scale(out[-1], brand)
    return out


JOINED_SRC = "catalog, joined by join_key_alt without a colour code"   # an exact alt-code MERGE: amber, says how
COLOUR[JOINED_SRC] = AMBER
FLAG_SRC = "flagged for a person"   # a FLAG row's reason: amber; finalize refuses the row until it is rewritten
COLOUR[FLAG_SRC] = AMBER
FLAG_CHECK = "Flagged lines (a person writes each; finalize refuses them until then)"


def line_ref(l):
    """An OC line's identity on its FLAG rows ('<document> line <n>'), whatever code a person later writes."""
    return f"{l['doc']} line {l['line_no']}"


def key_by_line(lines, rows, code_of, ref_of):
    """Re-key each OC line its PO rows name in the OC Line column (a FLAG row, or one a person rewrote from one) by
    the code written on those rows, or, while none is written, by its own '(<document> line <n>)'. Two flagged lines
    never share the blank code, and a code a person writes meets the line's quantities and price."""
    written = {}
    for r in rows:
        ref = str(ref_of(r) or "").strip()
        if ref:
            written.setdefault(ref, norm_code(code_of(r)))   # its first row: write the code on every row
    for l in lines:
        ref = line_ref(l)
        if ref in written:
            l["code"] = written[ref] or f"({ref})"
    return lines


def _colour_pattern(brand, l):
    """A regular expression matching the codes the line's join_key gives under any colour code, or None when the
    join_key prints no separator on each side of {colour_code} (ZZ01 + 2GR and ZZ012 + GR are one code, so the style
    cannot be told apart from the colour code)."""
    tpl = (brand or {}).get("join_key") or ""
    i = tpl.find("{colour_code}")
    if i < 0:
        return None
    before, after = tpl[:i], tpl[i + len("{colour_code}"):]
    if (before and before[-1].isalnum() or before.endswith("}")) or (after and (after[0].isalnum() or after[0] == "{")):
        return None
    sentinel = "\x00"
    filled = norm_code(tpl.replace("{colour_code}", sentinel).replace("{style}", str(l["style"] or ""))
                      .replace("{fabric}", str(l["fabric"] or "")).replace("{colour}", str(l["colour"] or "")))
    return re.compile(r"[^\s\W_]+".join(re.escape(x) for x in filled.split(sentinel)))


def live_colour(brand, catalog, l):
    """The live products of the line's style (its join_key under any colour code) whose title names the line's colour
    ('... in Black'), ARCHIVED products left out: [(code, product)]. Never the colour option, which holds the colour
    family (a Charcoal product's option is GREY). None when the join_key cannot tell the style from the colour code."""
    pat, name = _colour_pattern(brand, l), norm_colour(l.get("colour_name") or l.get("colour"))
    if pat is None:
        return None
    hits = []
    for code, ps in catalog.by_code.items():
        if pat.fullmatch(code):
            hits += [(code, p) for p in ps if p["status"].upper() != "ARCHIVED"
                     and norm_colour(title_colour(p["title"])[1]) == name]
    return sorted(hits, key=lambda h: (h[0], h[1]["id"]))


def place_unmapped(lines, brand, catalog):
    """A line whose colour has no code in colour_codes: joined by join_key_alt when that code is live (an exact code
    match: an amber MERGE, l["joined"] says how); else flagged for a person, with colour_codes_live naming the one live
    product of its style titled in its colour as a possible match (never merged onto it: a guess is a person's to
    accept)."""
    ign = brand.get("match_ignore") or ""
    for l in lines:
        if l.get("flag") or not l.get("unmapped"):
            continue
        said = (f"colour {l['unmapped']!r} on style {l['style']} is one the brand config's colour_codes_unsure leaves "
                "to a person" if unsure(brand, l["style"], l["unmapped"])
                else f"colour {l['unmapped']!r} has no code in the brand config's colour_codes")
        if l.get("code_alt"):
            product, note, _ = catalog.match(l["code_alt"], ign)
            if product is not None or note.startswith("AMBIGUOUS"):
                l["code"], l["joined"] = l["code_alt"], f"{said}; joined by join_key_alt as {l['code_alt']}"
                continue
            said += f", and join_key_alt's {l['code_alt']} is not live"
        if brand.get("colour_codes_live"):
            hits = live_colour(brand, catalog, l)
            if hits is None:
                said += "; colour_codes_live cannot tell the style from the colour code (no separator in the join_key)"
            elif len(hits) == 1:
                code, p = hits[0]
                said += (f"; possible match: {p['handle']} ({code}, ID {p['id']}), the one live product of style "
                         f"{l['style']} titled in {l['unmapped']} (colour_codes_live): if it is this product, MERGE "
                         "onto its ID")
            else:
                said += (f"; live products of style {l['style']} titled in {l['unmapped']}: "
                         f"{', '.join(sorted({c for c, _ in hits}))}, more than one" if hits
                         else f"; no live product of style {l['style']} is titled in {l['unmapped']}")
        l["flag"] = f"{said}: write the code (MERGE onto a live product, or NEW)"


def guard_duplicates(lines, brand, catalog):
    """duplicate_guard: a line whose code no live product has, while a live product of its style is titled in the colour
    it prints, is flagged naming that product: a NEW product under a guessed colour code would duplicate it."""
    if not brand.get("duplicate_guard"):
        return
    ign = brand.get("match_ignore") or ""
    for l in lines:
        if l.get("flag") or not l["code"]:
            continue
        product, note, _ = catalog.match(l["code"], ign)
        if product is not None or note.startswith("AMBIGUOUS"):
            continue
        hits = live_colour(brand, catalog, l) or []
        if hits:
            named = ", ".join(f"{p['handle']} ({c}, ID {p['id']})" for c, p in hits)
            l["flag"] = (f"{l['code']} is not live, but {named} is style {l['style']} titled in "
                         f"{l.get('colour_name') or l['colour']}: a NEW product would duplicate it (duplicate_guard); "
                         "write the code (MERGE onto its ID if it is this product, or NEW)")


def _gender_from(l, d):
    """Where a line's gender was printed: the line or its document, with the reader's own source for it when it
    recorded one (a JOOR collection name or ship-to/bill-to account)."""
    if l.get("gender"):
        where, src = f"{d['doc']} line {l['line_no']}", l.get("gender_from")
    elif d.get("gender"):
        where, src = f"the document {d['doc']}", d.get("gender_from")
    else:
        return None
    return f"{where} ({src})" if src else where


def _scale(l, brand):
    """The brand's size_scale on a line printing one of its marks: every size under its order gender's store name,
    the printed names kept in l["scaled"] ({store size: why}). Every consumer of oc_lines then reads store names."""
    scale = (brand or {}).get("size_scale")
    if not scale or not any(w in s for s in l["sizes_norm"] for w in scale["when"]):
        return
    gender, g_from = order_gender(l, brand)
    m = scale["maps"].get(gender)
    if not m:
        return
    sizes, l["scaled"] = {}, {}
    for s, q in l["sizes_norm"].items():
        t = m.get(s, s)
        sizes[t] = sizes.get(t, 0) + q
        if t != s:
            l["scaled"][t] = f"printed {s}, by the brand's size_scale for {gender} ({g_from})"
    l["sizes_norm"] = sizes
    for _, field, _ in ID_COLS:
        if l.get(field):
            l[field] = {m.get(norm_size(s), norm_size(s)): x for s, x in l[field].items()}


def join_alt(lines, catalog, ignore=""):
    """join_key_alt, tried only for a line whose join_key finds no live product (never when it finds one, or two):
    the line takes the alternative code when that finds a live product, or two (so the ambiguity FAILs). The swaps,
    as 'code -> alternative' texts. `ignore` is the brand's match_ignore, as for the join_key.

    A line that finds no live product under either code still takes the alternative when it is the line's
    export_code (oc_lines: the brand's export_styles spells the style the OC misprints, and join_key_alt makes the
    join_key's code from it): the NEW product is created under the store's spelling, which follows the brand's order
    export. It is not a swap, so it is not in the texts; its `printed_code`, as a swap's, keys every check by it."""
    out = []
    for l in lines:
        alt = l.get("code_alt")
        if not alt or alt == l["code"] or l.get("flag") or l.get("unmapped"):
            continue
        product, note, _ = catalog.match(l["code"], ignore)
        if product is not None or note.startswith("AMBIGUOUS"):
            continue
        product, note, _ = catalog.match(alt, ignore)
        if product is not None or note.startswith("AMBIGUOUS"):
            out.append(f"{l['code']} -> {alt}")
            l["printed_code"] = l["code"]   # the OC's own, for the MERGE row's Why
            l["code"] = alt
        elif alt == l.get("export_code"):   # NEW, under the store's spelling of the style the OC misprints
            l["printed_code"], l["code"] = l["code"], alt
    return out


def merge_repeats(lines):
    """Lines of one code at one unit price, RRP and gender (two orders of one product) as one line, sizes summed and
    every source line kept in `sources`; a code at two prices, or ordered for two genders (whose units go to two
    listings), stays as separate lines (its SKUs then repeat: FAIL). The merged codes, as 'code: doc line n + doc
    line m' texts."""
    groups = collections.defaultdict(list)
    for l in lines:
        groups[l["code"]].append(l)
    out, merged = [], []
    for l in lines:
        g = groups[l["code"]]
        if l.get("flag") or any(x.get("flag") for x in g) or len(g) == 1 or len({(round(x["price"], 4), x.get("rrp"), x.get("gender")) for x in g}) > 1:
            out.append(l)
            continue
        if l is not g[0]:
            continue
        sizes = collections.Counter()
        for x in g:
            sizes.update(x["sizes_norm"])
        src = [f"{x['doc']} line {x['line_no']}" for x in g]
        out.append(dict(l, sizes_norm=dict(sizes), qty=sum(x["qty"] for x in g),
                        line_value=round(sum(x["line_value"] for x in g), 2), sources=src))
        merged.append(f"{l['code']}: {' + '.join(src)}")
    return out, merged


def order_gender(l, brand):
    """(gender, where it came from) for a line's units: the line's own, then its document's, then the brand config's
    default_gender (the order's gender a unisex twin's units go to)."""
    if l.get("gender"):
        return l["gender"], f"printed on {l.get('gender_from') or 'the order'}"
    return brand["default_gender"], "the brand config's default_gender (the order prints none)"


TWIN_CHECK = "Unisex twins: units on the listing of the order's gender"
TWIN_SRC = "catalog, gender twin"   # a MERGE row on one of a unisex style's MEN/WOMEN listings: amber, naming the other
COLOUR[TWIN_SRC] = AMBER


def _src(l):
    return " + ".join(l.get("sources") or [f"{l['doc']} line {l['line_no']}"])


def _new_code(l, brand):
    """(source, why) of a NEW row's code: the OC's, green; amber when it is the store's spelling of a style the OC
    misprints (join_alt), with the code the OC prints."""
    why = f"{_src(l)} ({l['product_class']})"
    if not l.get("printed_code"):
        return "OC", why
    return "rule", (f"{why}; the OC prints {l['printed_code']}, and no live product has either code: the brand's "
                    f"export_styles and join_key_alt {brand['join_key_alt']!r} give {l['code']}, the style as its "
                    "order exports print it")


def _code_why(l, brand, code, live):
    """How a MERGE row's live code came from the code the OC prints: join_key_alt (join_alt), then match_ignore."""
    printed = l.get("printed_code") or code
    why = "" if printed == code else \
        f"; the OC prints {printed}, the brand's join_key_alt {brand['join_key_alt']!r} gives {code}"
    if live != code:
        why += ("" if printed != code else f"; the OC prints {code}") + \
            f", this live code once {brand['match_ignore']!r} is left out"
    return why


def build(docs, brand, catalog, history, tag_lookup, cart=None, prior_prices=None, titler=None, describer=None,
          exports=None):
    """`titler(pending, R) -> checks` (oc/agent/titles.run) may redraft NEW titles, colour words and colour family
    after they are resolved and before the title de-dupe, so its values meet the same de-dupe, prefix, handle,
    live-title and title checks. None leaves the draft exactly as the resolvers make it.

    The PO's Body HTML stays the brand's template. Each NEW product's house description (oc/describe.py, from the
    final title, Type and order-time facts) is drafted beside it, as one Review row per product with Column
    'Description', which the workbook writes as the Descriptions sheet and finalize turns into the separate
    description import (Colwyn, 2026-11-16, option B). `describer(pending, R) -> checks` (oc/agent/describe.run) may add
    AI prose to it.

    `exports` (oc.orderexport.load) are the brand's MAIN and PRE order exports, read as cart rows for the facts the OC
    does not print; their checks and Review rows are made before any line takes a live code."""
    lines = oc_lines(docs, brand)
    swapped = join_alt(lines, catalog, brand.get("match_ignore") or "")
    place_unmapped(lines, brand, catalog)
    guard_duplicates(lines, brand, catalog)
    lines, merged = merge_repeats(lines)
    dup = [c for c, n in collections.Counter(l["code"] for l in lines if not l.get("flag")).items() if n > 1]
    R = Resolver(brand, catalog, history, tag_lookup, lines, cart, exports)   # a flagged line is an OC product too
    rows, cells, checks = [], [], []
    export_checks, export_review = orderexport.joined(lines, exports, brand) if exports else ([], [])
    cur = {}

    def cell(row, key, value, source, detail):
        l = cur.get("line")
        if source == "OC" and l is not None and l.get("reader") == "ai":
            source, detail = AI_OC, f"read by AI from {l['doc']} line {l['line_no']}; {detail}"
        elif cartorder.is_cart_line(l, source, key):
            source, detail = cartorder.marked(l, key, detail)
        if cur.get("twin") and COLOUR[source] == GREEN:
            source, detail = TWIN_SRC, f"{detail}; {cur['twin']}"
        if l is not None and l.get("joined") and COLOUR[source] == GREEN:
            source, detail = JOINED_SRC, f"{detail}; {l['joined']}"
        row[key] = value
        cells.append((len(rows), key, value, source, detail))

    pending, off_run, twins, unknown, flagged, flag_rows = [], [], [], [], [], set()
    brand_sizes = _brand_sizes(R, brand.get("vendor"))
    has_live = _has_live(R, brand.get("vendor"))

    def flag(l, reason):
        """FLAG rows for a line the tool must not place: what is certain filled (sizes, quantities, cost), the code as
        printed or blank, the reason in the Flag column; the whole row amber."""
        _to_store_sizes(l, [], brand.get("size_map"))
        flagged.append(f"{l['code'] or str(l['style'] or '').strip() or l.get('description') or 'no style'} ({_src(l)}): {reason}")
        for size in sort_sizes(l["sizes_norm"]):
            row = {}
            cell(row, "Command", "FLAG", FLAG_SRC, f"{_src(l)}: {reason}")
            cell(row, "Vendor", brand["vendor"], "rule", "brand config")
            cell(row, "Option1 Name", brand["option1_name"], "rule", "house option order")
            cell(row, "Option2 Name", brand["option2_name"], "rule", "house option order")
            cell(row, "Option2 Value", size, *(("rule", l["size_notes"][size]) if size in l["size_notes"]
                                               else ("OC", "ordered size")))
            _money_cells(cell, row, R, brand, l["price"], l["sizes_norm"][size])
            cell(row, CODE, l["code"] or None, "OC" if l["code"] else FLAG_SRC,
                 _src(l) if l["code"] else f"{_src(l)}: left blank for a person to write")
            cell(row, SEASON, brand["season"], "rule", PICKED)
            cell(row, FLAG_COL, reason, FLAG_SRC, f"{_src(l)}: a person writes this line, then sets Command to NEW "
                                                   "or MERGE and clears this cell")
            cell(row, OC_LINE, line_ref(l), FLAG_SRC, "the OC line this row is: complete and reconcile key the line "
                                                      "by it, so the code a person writes here meets its quantities")
            flag_rows.add(len(rows))
            rows.append(row)
    spelled = []   # NEW lines under the store's spelling of a misprinted style (join_alt, export_code)
    if merged:
        checks.append(dict(Check="One product per code: lines of one code at one price merged", Result="INFO",
                           Detail="; ".join(merged)))
    if swapped:
        checks.append(dict(Check="Joined by join_key_alt (join_key finds no live product)", Result="INFO",
                           Detail="; ".join(swapped)))
    checks += export_checks
    for l in lines:
        cur["line"], cur["twin"] = l, None
        if l.get("flag"):
            flag(l, l["flag"])
            continue
        code, eur = l["code"], l["price"]
        gender, g_from = order_gender(l, brand)
        product, note, cands = catalog.match(code, brand.get("match_ignore") or "", gender)
        ambiguous = note.startswith("AMBIGUOUS")
        if ambiguous:
            checks.append(dict(Check="Join key resolves to one live product", Result="WARN",
                               Detail=f"{code}: {note}; drafted as a FLAG row for a person to pick"))
            flag(l, f"{code} is more than one live product ({note[len('AMBIGUOUS: '):]}): pick one and MERGE onto "
                    "its ID, or fix the store's codes")
            continue
        elif note.startswith(TWIN):
            cur["twin"] = (f"unisex twin: {l['qty']} units on this {gender} listing (order's gender {gender}, "
                           f"{g_from}); {note[len(TWIN) + 2:]}: move units across by hand if they belong there")
            twins.append(f"{code}: {l['qty']} units on {product['id']} {product['type']}, {gender} from {g_from}; "
                         f"{note[len(TWIN) + 2:]}")
        elif note:
            checks.append(dict(Check="ARCHIVED twin dropped", Result="INFO", Detail=f"{code}: {note}"))

        common = {}
        if product is not None:
            l["code"] = product["code"]   # match_ignore: the store's code, as the PO rows the checks compare carry
            live = {v["size"]: v for v in product["variants"]}
            _to_store_sizes(l, [{s: f"the live product {product['title']}" for s in live}], brand.get("size_map"))
            run = sort_sizes(set(live) | set(l["sizes_norm"]))
            run_src, run_why = "catalog", f"live sizes of {product['title']} plus ordered sizes"
            ptype, title = product["type"], product["title"]
            colour = collections.Counter(v["colour"] for v in product["variants"] if v["colour"]).most_common(1)
            colour = colour[0][0] if colour else ""
            made, made_src, made_why = R.made_in(code, product)
            for size in run:
                v = live.get(size)
                row = {}
                rows_i = len(rows)
                cell(row, "Command", "MERGE", "catalog", f"join key {code} is live product {product['id']}")
                cell(row, "ID", product["id"], "catalog", "live product ID")
                cell(row, "Handle", product["handle"], "catalog", "live handle (review only; never imported)")
                cell(row, "Title", title, "catalog", "live title")
                cell(row, "Vendor", brand["vendor"], "rule", "brand config")
                cell(row, "Type", ptype, "catalog", "live type")
                cell(row, "Status", brand["status"], "rule", "brand config")
                cell(row, "Published", brand["published_merge"], "rule", "carryover convention")
                cell(row, "Option1 Name", brand["option1_name"], "rule", "house option order")
                cell(row, "Option1 Value", (v or {}).get("colour") or colour, "catalog", "live colour option")
                cell(row, "Option2 Name", brand["option2_name"], "rule", "house option order")
                if v:
                    cell(row, "Option2 Value", size, *(("rule", l["size_notes"][size]) if size in l["size_notes"]
                                                       else ("catalog", "live variant")))
                elif l.get("reader") == "ai":
                    cell(row, "Option2 Value", size, AI_NEW_SIZE,
                         f"read by AI from {l['doc']} line {l['line_no']}; ordered size the live product does not "
                         "have: check it against the PDF")
                elif _off_run(size, live):
                    runs = ", ".join(sort_sizes(live))
                    cell(row, "Option2 Value", size, OFF_RUN, f"ordered size outside the live product's run ({runs}): "
                         "a second size system on one product? Check the size map before importing")
                    off_run.append(f"{code} {size} on {title} (live {runs})")
                elif _unknown_size(size, brand_sizes):
                    cell(row, "Option2 Value", size, UNKNOWN_SIZE, f"ordered size the live product does not have, and "
                         f"{_why_unknown(size, brand_sizes, has_live)}: map it (size_map, size_scale) or check it against the OC before "
                         "importing")
                    unknown.append(f"{code} {size} on {title} (live {', '.join(sort_sizes(live))})")
                else:
                    cell(row, "Option2 Value", size, "OC", "ordered size the live product does not have")
                if v:
                    cell(row, "Variant SKU", v["sku"], "catalog", "live SKU")
                    price = max(v["price"] or 0, v["compare_at"] or 0)
                    cell(row, "Variant Price", price, "catalog",
                         "live full price" + (f" (live is on sale at A${v['price']:g})" if (v["compare_at"] or 0) > (v["price"] or 0) else ""))
                else:
                    sku, s, why = R.next_sku(sku_gender(ptype))
                    cell(row, "Variant SKU", sku, s, why + " (new size on a live product)")
                    prices = collections.Counter(max(x["price"] or 0, x["compare_at"] or 0) for x in product["variants"])
                    price = prices.most_common(1)[0][0]
                    cell(row, "Variant Price", price, "catalog", "live full price of the product's other sizes")
                cell(row, "Variant Compare At Price", price, "rule", "compare-at = price on a buy sheet")
                _money_cells(cell, row, R, brand, eur, l["sizes_norm"].get(size, 0))
                cell(row, CODE, product["code"], "OC" if product["code"] == code else "catalog",
                     _src(l) + _code_why(l, brand, code, product["code"]))
                cell(row, SEASON, brand["season"], "rule", MERGE_SEASON)
                cell(row, MADE_IN, made, made_src, made_why)
                cell(row, NEW_SALE, product["new_sale"] or brand["new_sale"], "catalog", "live new_sale")
                rows.append(row)
            continue

        # ---- NEW: resolve now, emit after titles are de-duplicated -------------
        if l.get("printed_code"):
            spelled.append(f"{l['printed_code']} -> {code}")
        cname, cn_src, cn_why = housestyle.colour_words(
            brand, *R.colour_name(code, l.get("colour_name") or l.get("colour") if brand.get("colour_name_printed")
                                  else l.get("colour_name") if brand.get("colour_name_from_oc") else None,
                                  printed=brand.get("colour_name_printed")))
        gender, pclass = R.gender_of(code, l["gender"]), R.product_class_of(code, l["product_class"])
        ptype, t_src, t_why = R.product_type(code, pclass, gender)
        title, ti_src, ti_why = housestyle.new_title(brand, R, code, *R.title(code, pclass, cname))
        cut = f" in {cname}"   # the title is "<name> in <colour name>", in house style
        name = (title[:-len(cut)] if title.endswith(cut) else title, ti_src, ti_why)
        own = R.title(code, pclass, cname)   # house style that left the name alone keeps the name's own source
        name = (name[0], own[1], own[2]) if own[0].endswith(cut) and own[0][:-len(cut)] == name[0] else name
        if worse(cn_src, ti_src) == cn_src and COLOUR[cn_src] != COLOUR[ti_src]:
            ti_src, ti_why = cn_src, f"{ti_why}; colour name: {cn_why}"
        sib, counts = _live_size_names(R, code, brand.get("vendor"))
        _to_store_sizes(l, sib, brand.get("size_map"), counts)
        pending.append(dict(
            l=l, code=code, eur=eur, gender=gender, ptype=(ptype, t_src, t_why), title=[title, ti_src, ti_why],
            fam=R.colour_family(code, cname), run=R.size_run(code, l["sizes_norm"], ptype),
            price=cartorder.with_prior_price(R.retail(code, l), code, prior_prices), made=R.made_in(code),
            comp=R.composition(code), pclass=pclass, name=name, colour=(cname, cn_src, cn_why)))

    if spelled:
        checks.append(dict(Check=SPELLED_CHECK, Result="INFO", Detail="; ".join(spelled) + (
            ": no live product has either code, so each NEW product is created under the store's spelling, the style "
            "the brand's order exports print (export_styles), not the OC's")))
    if titler is not None and pending:
        checks += titler(pending, R)
    _lead_style_numbers(pending, brand)
    _dedupe_titles(pending, R, brand, checks)
    housestyle.mark_live_titles(pending, catalog, checks)
    checks += _placeholder_body_rows(pending) + _archived_rows(pending, R) + _type_fallback_rows(R) + _type_dispute_rows(R) + _type_was_rows(R) + _colour_letter_rows(
        pending, R, {norm_code(c) for c in brand.get("colour_codes_confirmed_new") or ()})
    checks += describe.run(pending, R, describer)
    housestyle.mark_title_typos(pending, checks)   # last: it changes no title, only shades it
    for n in pending:
        l, code, eur = n["l"], n["code"], n["eur"]
        cur["line"] = l
        title, ti_src, ti_why = n["title"]
        ptype, t_src, t_why = n["ptype"]
        fam, f_src, f_why = n["fam"]
        run, run_src, run_why = n["run"]
        run = one_name_per_size(run, l["sizes_norm"])   # siblings that spell a size two ways give it one name
        price, p_src, p_why = n["price"]
        made, made_src, made_why = n["made"]
        comp, comp_src, comp_why = n["comp"]
        n["row0"] = len(rows)   # the product's first PO row, where the Review points for its description
        for size in run:
            row = {}
            cell(row, "Command", "NEW", "catalog", f"join key {code} is not a live product")
            cell(row, "Title", title, ti_src, ti_why)
            cell(row, "Vendor", brand["vendor"], "rule", "brand config")
            cell(row, "Type", ptype, t_src, t_why)
            cell(row, "Body HTML", R.body_html(code, comp, made, comp_src == "catalog"), "guess" if "guess" in (comp_src, made_src)
                 else "cart" if "cart" in (comp_src, made_src) else "catalog",
                 f"template; composition: {comp_why}; made in: {made_why}")
            cell(row, "Status", brand["status"], "rule", "brand config")
            cell(row, "Published", brand["published_new"], "rule",
                 "created Active and off the Online Store; it can still show in POS and other sales channels")
            cell(row, "Option1 Name", brand["option1_name"], "rule", "house option order")
            cell(row, "Option1 Value", fam, f_src, f_why)
            cell(row, "Option2 Name", brand["option2_name"], "rule", "house option order")
            if size in l["sizes_norm"] and _unknown_size(size, brand_sizes):
                cell(row, "Option2 Value", size, UNKNOWN_SIZE, f"ordered size, and {_why_unknown(size, brand_sizes, has_live)}: map it "
                     "(size_map, size_scale) or check it against the OC before importing")
                unknown.append(f"{code} {size} on NEW {title}")
            else:
                cell(row, "Option2 Value", size, *(("rule", l["size_notes"][size]) if size in l["size_notes"] else
                                                   ("OC", "ordered size") if size in l["sizes_norm"] else
                                                   (run_src, run_why)))
            sku, s_, why = R.next_sku(sku_gender(ptype or R.type_was.get(code)))
            cell(row, "Variant SKU", sku, s_, why)
            cell(row, "Variant Price", price, p_src, p_why)
            compare = f"={PRICE_COL}{len(rows) + 2}"   # this row's Variant Price, so a typed price is copied
            if price is None:
                cell(row, "Variant Compare At Price", compare, p_src,
                     f"{p_why}; this cell copies Variant Price (a formula): type the price there")
            else:
                cell(row, "Variant Compare At Price", compare, "rule", "compare-at = price at creation (a formula)")
            _money_cells(cell, row, R, brand, eur, l["sizes_norm"].get(size, 0))
            cell(row, CODE, code, *_new_code(l, brand))
            cell(row, SEASON, brand["season"], "rule", PICKED)
            cell(row, MADE_IN, made, made_src, made_why)
            cell(row, NEW_SALE, brand["new_sale"], "rule", "new stock is created NEW")
            cell(row, TITLE_TAG, R.title_tag(title), ti_src, "house title_tag template over the drafted title")
            for col, field, what in ID_COLS:
                ids = {norm_size(s): x for s, x in (l.get(field) or {}).items()}
                was = (l.get("id_printed") or {}).get((field, size)) or [size]
                named = "" if was == [size] else f" (named {size})"
                if ids.get(size):
                    cell(row, col, ids[size], "OC",
                         f"{what} printed for size {' and '.join(was)}{named} on {l['doc']} line {l['line_no']}")
                elif len(was) > 1:   # two printed sizes the store names one way, with different identifiers
                    cell(row, col, None, "rule", f"left blank: {l['doc']} line {l['line_no']} prints a different {what} "
                                                 f"for each of sizes {' and '.join(was)}, which the store names {size}")
            rows.append(row)

    names = collections.defaultdict(set)
    for r in rows:
        if r["Command"] != "FLAG":
            names[r.get(CODE)].add(r.get("Option2 Value"))
    clash = [f"{c}: " + ", ".join(" and ".join(g) for g in size_clashes(ss)) for c, ss in names.items() if size_clashes(ss)]
    if clash:
        checks.append(dict(Check=SIZE_NAMES_CHECK, Result="WARN", Detail=(
            f"{len(clash)} product(s) carry one size under two names, because the live product holds both: "
            + "; ".join(clash) + ". Keep the store's name and move the quantity onto it.")))
    if cart is not None and not cartorder.from_cart(lines):
        checks += cart_checks(lines, cart, brand)
    if off_run:
        checks.append(dict(Check="New sizes on live products stay in their size run", Result="WARN",
                           Detail="; ".join(off_run)))
    if unknown:
        checks.append(dict(Check=UNKNOWN_SIZE_CHECK, Result="WARN", Detail=(
            f"{len(unknown)} ordered size(s) are in no size system or on no live product of the brand, so each mints "
            "a SKU under a name the store does not use (amber in the sheet): " + "; ".join(unknown))))
    if twins:
        checks.append(dict(Check=TWIN_CHECK, Result="WARN", Detail=(
            f"{len(twins)} line(s) of a style live as both a MEN and a WOMEN product: every unit went to the listing "
            "of the order's gender, none split. Move units to the other listing by hand where they belong: "
            + "; ".join(twins))))
    eans = [f"{_src(l)} {l['ean_line']}" for l in lines if l.get("ean_line") is not None]
    if eans:
        checks.append(dict(Check="EANs per size", Result="WARN", Detail=(
            f"{len(eans)} line(s) print one EAN for the whole line, not one per size; a GTIN names one size, so it is "
            "left out of every size's row (write each size's GTIN, or leave them blank): " + "; ".join(eans))))
    if flagged:
        checks.append(dict(Check=FLAG_CHECK, Result="WARN", Detail=(
            f"{len(flagged)} line(s) drafted as FLAG rows (amber, the reason in the Flag column), with their sizes, "
            "quantities and cost; write each and set its Command to NEW or MERGE: " + "; ".join(flagged))))
    checks = _draft_checks(docs, lines, rows, R, brand, catalog, tag_lookup, dup) + checks
    checks += run_checks(rows, R, brand, catalog)
    checks += printed_season_rows(docs, brand)
    if cartorder.from_cart(lines):
        checks = cartorder.cart_wording(checks)
    review = [review_row(i + 2, rows[i].get(CODE), rows[i].get("Option2 Value"), k, v, s, w)
              for i, k, v, s, w in cells]
    review += describe.review_rows(pending)   # after every PO cell's row: one per NEW product, its own place
    review += export_review
    fills = {(i, k): COLOUR.get(s, "red") for i, k, v, s, w in cells}
    fills.update({(i, k): AMBER for i in flag_rows for k in PO_HEADER if k})   # a FLAG row is amber end to end
    return rows, review, checks, fills


PICKED = "the season picked for this run"
# Almost every re-bought product on the hand-made POs, and every carryover upload, carries the buy season (checked
# 2026-11-16). PU-merge then moves each re-bought product to it.
MERGE_SEASON = PICKED + ": a re-bought product takes the buy season, as on the hand-made POs"
SEASON_CHECK = "Season of this order (picked for the run)"
PREFIX_CHECK = "SKU prefix of new SKUs"


PRINTED_CHECK = "Season printed on the order confirmation"
# A season as the readers return it (p3m "FW99", thugclub "SS99", a pre-collection "PRE-SS99", admilano "2099 SS")
# or as an OTB document number prints it ("SS - 2099/01-62-0001").
OTB_DOC = re.compile(r"^(SS|FW)\s*-\s*20(\d{2})/")   # the whole start of an OTB document number, as otb.parse reads it
PRINTED = (re.compile(r"(?<![A-Z])(SS|FW|AW|S/S|F/W|A/W)\s*-?\s*(?:20)?(\d{2})(?!\d)"),
           re.compile(r"(?<!\d)20(\d{2})\s*(SS|FW|AW)(?![A-Z])"))


def printed_season(text):
    """The store's spelling of a season an order confirmation prints ('SS - 2099/01-62-0001' -> 'S/S 99'), else None."""
    t = str(text or "").upper()
    m = PRINTED[0].search(t)
    half, yy = (m.group(1), m.group(2)) if m else (None, None)
    if m is None:
        m = PRINTED[1].search(t)
        if m is None:
            return None
        yy, half = m.group(1), m.group(2)
    return f"{'S/S' if half in ('SS', 'S/S') else 'F/W'} {yy}"


def printed_by(d, brand):
    """The season one confirmation prints, from the two sources the README names only: the `season` a fixed reader
    returns (p3m, thugclub, admilano), else, for an otb brand, its OTB document number ("SS - 2099/..."). None for a
    document read by AI or from a cart (its doc is the cart's label, "cart <session or file name>"), and never another
    reader's document number."""
    if d.get("reader") or any(l.get("reader") for l in d.get("lines") or []):
        return None
    s = printed_season(d.get("season"))
    m = OTB_DOC.match(str(d.get("doc") or "")) if s is None and brand.get("adapter") == "otb" else None
    return f"{'S/S' if m.group(1) == 'SS' else 'F/W'} {m.group(2)}" if m else s


def printed_season_rows(docs, brand):
    """PASS when every season the confirmations print (printed_by) is the one picked; WARN naming them when one is
    not; nothing when none prints a season the tool can read."""
    seen = collections.defaultdict(list)
    for d in docs:
        s = printed_by(d, brand)
        if s:
            seen[s].append(str(d["doc"]))
    if not seen:
        return []
    season = brand["season"]
    other = {s: ds for s, ds in seen.items() if s != season}
    if not other:
        return [dict(Check=PRINTED_CHECK, Result="PASS",
                     Detail=f"{season}, as picked, on {_n(len(seen[season]), 'confirmation')}")]
    said = "; ".join(f"{', '.join(ds[:3])}{' and more' if len(ds) > 3 else ''} print{'s' if len(ds) == 1 else ''} {s}"
                     for s, ds in sorted(other.items()))
    return [dict(Check=PRINTED_CHECK, Result="WARN",
                 Detail=f"the season picked is {season}, but {said}. Check the pick before importing: every row "
                        f"carries it, and PU-merge moves each re-bought product to it")]


def sku_gender(ptype):
    """The gender whose SKU prefix a product takes: its Type's first word (MEN, WOMEN, UNISEX), else None."""
    word = str(ptype or "").split(" ")[0].upper()
    return word if word in GENDERS else None


def _n(n, one, many=None):
    return f"{n} {one if n == 1 else many or one + 's'}"


def run_checks(rows, R, brand, catalog):
    """The season every row carries and what it does to re-bought products, and the SKU prefixes new SKUs took.
    The season is INFO, or WARN when a re-bought product is live in a later season than the one picked (an older
    pick would move it back). The prefix is WARN, naming its sku_prefix_from sentence, when the config marks the season's
    half "derived from live, check" or "not live, check"; INFO for a prefix the config sets by hand."""
    season = brand["season"]
    new = sum(1 for r in rows if r["Command"] == "NEW")
    merge = [r for r in rows if r["Command"] == "MERGE"]
    ids = list(dict.fromkeys(r["ID"] for r in merge))
    live = collections.Counter(catalog.products[i]["season"] or "(none)" for i in ids if i in catalog.products)
    moving = {s: n for s, n in live.items() if s != season}
    later = {s: n for s, n in moving.items() if (season_order(s) or (-1, -1)) > season_order(season)}
    detail = (f"{season}, picked for this run, on {_n(new, 'NEW row')} and {_n(len(merge), 'MERGE row')} "
              f"({_n(len(ids), 're-bought product')})")
    if moving:
        detail += (f"; re-bought products live in another season move to {season} when PU-merge is imported: "
                   + ", ".join(f"{s} ({n})" for s, n in sorted(moving.items())))
    if later:
        n = sum(later.values())
        detail += (f". {_n(n, 're-bought product is', 're-bought products are')} live in a later season than "
                   f"{season} ({', '.join(f'{s} ({k})' for s, k in sorted(later.items()))}): check the season picked")
    out = [dict(Check=SEASON_CHECK, Result="WARN" if later else "INFO", Detail=detail)]
    if R.prefixes:
        used = ", ".join(f"{p} ({g + ', ' if g else ''}{_n(n, 'SKU')})" for (p, g), n in R.prefixes.items())
        _, note = prefix_mark(brand)
        out.append(dict(Check=PREFIX_CHECK, Result="INFO" if note is None else "WARN",
                        Detail=f"{used} for {season}, set in the brand config" if note is None else
                        f"{used} for {season}: {note}"))
    return out


def cart_checks(lines, cart, brand=None):
    """How the cart lines up with the OC. Zero shared codes means the wrong cart."""
    cur = cost_currency(brand)
    rows = cart["rows"]
    oc = {}
    for l in lines:
        oc.setdefault(l["code"], l)
    hit = [c for c in oc if c in rows]
    oc_only = sorted(c for c in oc if c not in rows)
    cart_only = sorted(c for c in rows if c not in oc)
    out = [dict(Check="Cart matches this OC", Result="PASS" if hit else "FAIL",
                Detail=f"{len(hit)} of {len(oc)} OC codes are in {cart['label']} ({len(rows)} cart rows, "
                       f"sheet '{cart['sheet']}')" + ("" if hit else "; wrong cart for this OC, nothing taken from it")),
           dict(Check="OC codes not in the cart", Result="INFO",
                Detail=f"{len(oc_only)} code(s), drafted without cart data" + (": " + ", ".join(oc_only) if oc_only else "")),
           dict(Check="Cart codes not on the OC", Result="INFO",
                Detail=f"{len(cart_only)} code(s), ignored" + (": " + ", ".join(cart_only) if cart_only else ""))]
    diff = [(c, rows[c]["wholesale"], oc[c]["price"]) for c in hit
            if rows[c]["wholesale"] is not None and abs(rows[c]["wholesale"] - oc[c]["price"]) > 0.005]
    if diff:
        out.append(dict(Check="Cart wholesale differs from the OC (the OC's is used)", Result="INFO",
                        Detail=f"{len(diff)} code(s): " + "; ".join(f"{c} cart {w:g} vs OC {cur} {p:g}" for c, w, p in diff)))
    if cart["duplicates"]:
        out.append(dict(Check="One cart row per code", Result="WARN",
                        Detail=f"{len(cart['duplicates'])} code(s) on 2+ rows, first row used: " + ", ".join(cart["duplicates"])))
    return out


def _dedupe_titles(pending, R, brand, checks):
    """Matrixify groups NEW rows by Title, so two codes may never share one, and a
    title whose handle is already live would fail as a duplicate. Prefix one
    gender's product (brand `title_prefixes`, default the women's with
    `womens_prefix`); whatever still collides is a FAIL."""
    prefixes = brand.get("title_prefixes") or {"WOMEN": brand["womens_prefix"]}
    for _ in range(2):
        groups = collections.defaultdict(list)
        for n in pending:
            groups[slug(n["title"][0])].append(n)
        for key, ns in groups.items():
            taken = R.handle_taken(ns[0]["title"][0])
            if len(ns) < 2 and not taken:
                continue
            for n in ns:
                pre = prefixes.get(n["gender"] or "")
                if pre and not n["title"][0].startswith(pre):
                    n["title"] = [pre + n["title"][0], n["title"][1] if n.get("ai") else "rule",
                                  n["title"][2] + f"; '{pre.strip()}' prefix keeps it apart from a same-named product"]
    if brand.get("title_style_number"):
        _number_same_names(pending, R)
    groups = collections.defaultdict(list)
    for n in pending:
        groups[slug(n["title"][0])].append(n)
    for key, ns in groups.items():
        if len(ns) > 1:
            checks.append(dict(Check="One manufacture code per NEW title", Result="FAIL",
                               Detail=f"'{ns[0]['title'][0]}' on " + ", ".join(n["code"] for n in ns)))
            for n in ns:
                n["title"][1] = "guess"
        if R.handle_taken(ns[0]["title"][0]):
            checks.append(dict(Check="NEW title does not collide with a live handle", Result="FAIL",
                               Detail=f"'{ns[0]['title'][0]}' -> /{key} already exists"))
            for n in ns:
                n["title"][1] = "guess"


def _type_fallback_rows(R):
    """WARN naming each NEW product whose Type no live or past-PO sibling gave, with the Type taken and how."""
    old = any(" is on the old Type " in why for _, _, why in R.type_fallbacks)   # a sibling was passed over
    return [dict(Check=TYPE_FALLBACK_CHECK, Result="WARN",
                 Detail=f"{len(R.type_fallbacks)} NEW product(s): " + "; ".join(
                     f"{code}: {t} ({why})" for code, t, why in sorted(R.type_fallbacks))
                        + (". Check each" if old else ". No sibling carries a Type: check each"))] if R.type_fallbacks else []


def _type_was_rows(R):
    """WARN naming each NEW product left without a Type because its evidence says only a split or re-sorted one."""
    return [dict(Check=TYPE_WAS_CHECK, Result="WARN",
                 Detail=f"{len(R.type_was)} NEW product(s): " + "; ".join(
                     f"{code}: {R.type_was_why[code]}" for code in sorted(R.type_was))
                        + ". Pick the subtype for each")] if R.type_was else []


def _placeholder_body_rows(pending):
    """WARN naming each NEW product whose Body HTML would say 'Made in -' or carry a placeholder composition."""
    hit = []
    for n in pending:
        gaps = [what for what, (v, *_) in (("composition", n["comp"]), ("made in", n["made"]))
                if str(v or "").strip().casefold() in describe.PLACEHOLDERS]
        if gaps:
            hit.append(f"{n['title'][0]} ({n['code']}): {' and '.join(gaps)}")
    return [dict(Check=PLACEHOLDER_BODY_CHECK, Result="WARN",
                 Detail=f"{len(hit)} NEW product(s) with 'Made in -' or a placeholder composition: " + "; ".join(hit)
                        + ". Fill from the line sheet or the labels")] if hit else []


def _number_same_names(pending, R):
    """brand title_style_number: a NEW title another NEW product or a live handle already has takes the first free
    number after it, "<title> 2", the house's own way for a same-named product (live "Z90000 Belt in Black 2",
    handle -2): a style ordered in a second fabric or colour code that names the same colour. The first NEW product of
    a name the store does not hold keeps it."""
    groups = collections.defaultdict(list)
    for n in pending:
        groups[slug(n["title"][0])].append(n)
    used = set(groups)
    for key, ns in groups.items():
        taken = R.handle_taken(ns[0]["title"][0])
        if len(ns) < 2 and not taken:
            continue
        for i, n in enumerate(ns):
            if i == 0 and not taken:
                continue
            title, k = n["title"][0], 2
            while R.handle_taken(f"{title} {k}") or slug(f"{title} {k}") in used:
                k += 1
            used.add(slug(f"{title} {k}"))
            apart = f"the live /{key}" if taken else f"{ns[0]['code']}, a NEW product of the same name"
            n["title"] = [f"{title} {k}", n["title"][1] if n.get("ai") else "rule",
                          f"{n['title'][2]}; ' {k}' keeps it apart from {apart} (house style for a same-named "
                          "product, brand title_style_number)"]


def _why_unknown(size, names, has_live=False):
    if names:
        return "no live product of the brand carries it"
    if has_live:
        return "no live product of the brand carries a size name, and it is in no size system"
    return "the brand has no live product and it is in no size system"


def _has_live(R, vendor):
    """True when the brand has a live (not ARCHIVED) product, sized or not."""
    return any(p["status"].upper() != "ARCHIVED" and vendor_key(p.get("vendor")) == vendor_key(vendor)
               for p in R.cat.products.values())


def _off_run(size, live):
    """True when a new size is in another size system than every live size of the product (XS on a 38-44 run)."""
    kinds = {size_system(s) for s in live}
    return bool(live) and None not in kinds and size_system(size) not in kinds | {None}


def money_matches(value, oc_value):
    """The PO's money against the OC's, both as quantity x the OC's unrounded unit price, within a cent. Never a sum
    of the cent-rounded Total Order rows: they drift half a cent a row from an OC priced in fractions of a cent."""
    return abs(value - oc_value) < 0.01


def oc_value(lines):
    """The OC's own value in its source unit: every ordered size x its line's unrounded unit price."""
    return sum(sum(l["sizes_norm"].values()) * l["price"] for l in lines)


LEAD_NUMBER = re.compile(r"^(?=[A-Z0-9]*\d)[A-Z0-9]{4,}\s+", re.I)   # a title's leading style number
TYPE_DISPUTE_CHECK = "NEW Type where live siblings disagree"
ARCHIVED_CHECK = "NEW line is not an ARCHIVED product"
TYPE_FALLBACK_CHECK = "NEW Type not from a live or past-PO sibling"
TYPE_WAS_CHECK = "NEW Type left blank: the store split or re-sorted it"
PLACEHOLDER_BODY_CHECK = "NEW Body HTML has a composition and a country of origin"
COLOUR_LETTER_CHECK = "NEW colour code differs from a live one by its first letter only"


def _lead_style_numbers(pending, brand):
    """brand title_style_number: every NEW title starts with its OC line's own style, never a number a sibling's
    title started with (a live title can carry a cut-off one)."""
    if not brand.get("title_style_number"):
        return
    for n in pending:
        style = str(n["l"].get("style") or "").strip()
        if not style:
            continue
        for key in ("title", "name"):
            text, src, why = n[key]
            m = LEAD_NUMBER.match(text)
            rest = text[m.end():] if m else text
            if text.startswith(style + " ") and (not m or m.group(0).strip() == style):
                continue
            said = f"; '{m.group(0).strip()}' from the sibling's title dropped" if m else ""
            n[key] = [f"{style} {rest}", src, f"{why}; led by the line's style {style} (brand title_style_number){said}"]
        n["name"] = tuple(n["name"])


def _type_dispute_rows(R):
    if not R.type_disputes:
        return []
    return [dict(Check=TYPE_DISPUTE_CHECK, Result="WARN", Detail="; ".join(
        f"{code}: {label} siblings carry {', '.join(kinds)}; "
        + (f"took {t}, the newest season's ({season or 'no season'})" if t else "left blank")
        for code, label, kinds, t, season in R.type_disputes) + ". Check each Type.")]


def _archived_rows(pending, R):
    """WARN naming each NEW line whose code is an ARCHIVED product's (read without the brand's code_prefix)."""
    hit = [f"{n['code']} = archived {p['code']} '{p['title']}' ({p.get('season') or 'no season'}, /{p['handle']})"
           for n in pending for p in R.archived_matches(n["code"])]
    return [dict(Check=ARCHIVED_CHECK, Result="WARN",
                 Detail=f"{len(hit)} NEW line(s) are ARCHIVED products: " + "; ".join(hit)
                        + ". Decide whether each is a new product or the archived one brought back")] if hit else []


def _colour_letter_rows(pending, R, confirmed=()):
    """A NEW line whose colour code is a live product's of the same style+fabric but for its first letter
    (Q9099 ordered, R9099 live): the same colour under another code, or a new colour. The join is left alone."""
    hit = []
    for n in pending:
        _, body, colour = split_code(n["code"])
        for p in R.siblings(n["code"], "fabric"):
            _, pbody, pc = split_code(p["code"])
            if pbody == body and len(pc) == len(colour) > 1 and pc[1:] == colour[1:] and pc[0] != colour[0]:
                said = "NEW, buyer confirmed different colour" if n["code"] in confirmed else "ask the brand"
                hit.append(f"{n['code']} (new) vs live {p['code']} ({p['handle']}): {said}")
    return [dict(Check=COLOUR_LETTER_CHECK, Result="WARN",
                 Detail="; ".join(sorted(set(hit))) + ". Where it says ask the brand, find out whether it is the live "
                                                       "colour under another code before importing: a NEW product may "
                                                       "duplicate a live one")] if hit else []


def _money_cells(cell, row, R, brand, eur, qty):
    cur = cost_currency(brand)
    cell(row, "Variant Cost", R.cost(eur), "rule", f"{cur} {eur:g} x {brand['cost_multiplier']} (season cost convention)")
    cell(row, COST_PRICE, fmt_money(eur, cur), "OC", "confirmed unit price")
    cell(row, "Wholesale Price", eur, "OC", "confirmed unit price")
    cell(row, "Order Qty", qty, "OC" if qty else "rule", "confirmed quantity" if qty else "size in the run, not ordered")
    cell(row, "Total Order", round(qty * eur, 2), "OC", "Order Qty x Wholesale Price")


def _draft_checks(docs, lines, rows, R, brand, catalog, tag_lookup, dup):
    from .adapters import otb
    t = otb.totals(docs)
    cur = cost_currency(brand)
    out = []
    ok = t["units"] == t["printed_units"] and abs(t["value"] - t["printed_value"]) < 0.01
    rec = [d["doc"] for d in docs if any(r.startswith("totals") for r in d.get("recomputed") or [])]
    out.append(dict(Check="OC totals reproduced (parsed = printed)", Result="FAIL" if not ok else "INFO" if rec else "PASS",
                    Detail=f"{t['docs']} confirmations, {t['lines']} lines, {t['units']} units, {cur} {t['value']:,.2f} "
                           + (f"(printed {t['printed_units']} / {cur} {t['printed_value']:,.2f})" if not rec else
                              f"(recomputed from the lines: {', '.join(rec)} print(s) no totals, so nothing to compare)")))
    units = sum(r["Order Qty"] for r in rows)
    value = sum(r["Order Qty"] * r["Wholesale Price"] for r in rows)
    column = round(sum(r["Total Order"] for r in rows), 2)   # each row rounded to the cent: shown, never compared
    ok = units == t["units"] and money_matches(value, oc_value(lines))
    out.append(dict(Check="PO Order Qty and Total Order equal the OC", Result="PASS" if ok else "FAIL",
                    Detail=f"{units} units, {cur} {value:,.2f}" + (
                        f" (the Total Order column, each row rounded to the cent, sums to {cur} {column:,.2f})"
                        if abs(column - value) >= 0.005 else "")))
    oc_q = collections.Counter()
    for l in lines:
        for s, q in l["sizes_norm"].items():
            oc_q[(l["code"], s)] += q
    po_q = collections.Counter()
    for r in rows:
        po_q[(r[CODE] or "", norm_size(r["Option2 Value"]))] += r["Order Qty"]   # a FLAG row's blank code is ""
    bad = [k for k in set(oc_q) | set(po_q) if oc_q[k] != po_q[k]]
    out.append(dict(Check="Qty per code+size equals the OC", Result="FAIL" if bad else "PASS",
                    Detail=f"{len(bad)} mismatches" + (f": {sorted(bad)[:5]}" if bad else "")))
    if dup:
        out.append(dict(Check="Each join key on one OC line", Result="WARN", Detail=f"repeated: {dup}"))
    new = [r for r in rows if r["Command"] == "NEW"]
    types = set(tag_lookup)
    blank_t = sorted({(r[CODE], r["Title"]) for r in new if not r["Type"]})
    badt = sorted({r["Type"] for r in new if r["Type"] and r["Type"] not in types}) + (
        [f"(blank) on {len(blank_t)} product(s): " + "; ".join(f"{t} ({c})" for c, t in blank_t)] if blank_t else [])
    out.append(dict(Check="Every NEW Type is in expected_tags.xlsx", Result="FAIL" if badt else "PASS",
                    Detail=", ".join(badt) or f"{len({r['Type'] for r in new})} Types"))
    mt = [r for r in rows if r["Command"] == "MERGE" and r["Type"] not in types]
    if mt:
        out.append(dict(Check="MERGE (live) Type is in expected_tags.xlsx", Result="WARN",
                        Detail=", ".join(sorted({f"{r['Title']}: {r['Type']}" for r in mt}))))
    floor = brand["margin_floor"]
    blank = [r for r in new if r["Variant Price"] is None]
    out.append(dict(Check=PRICE_CHECK, Result="FAIL" if blank else "PASS",
                    Detail=(f"{NO_RRP}: {len(blank)} of {len(new)} rows, {len({r[CODE] for r in blank})} products. "
                            "Type each retail price into the sheet." if blank else f"{len(new)} rows priced")))
    priced = [r for r in new if r["Variant Price"] is not None]
    low = sorted({(r[CODE], r["Variant Price"], r["Variant Cost"]) for r in priced
                  if r["Variant Price"] / r["Variant Cost"] < floor})
    out.append(dict(Check=f"NEW rows clear the {floor}x margin", Result="FAIL" if low else "PASS",
                    Detail=(f"{len(low)} brand RRP(s) under the floor, kept as the brand gave them (never raised): "
                            + "; ".join(f"{c} A${p:g} / A${k:g} = {p / k:.2f}x" for c, p, k in low)
                            + ". Step 2's margin gate refuses them: agree a price, or ask Colwyn about the floor."
                            if low else f"{len(priced)} priced rows" + (f"; {len(blank)} blank rows have no price "
                                                                        "to check yet" if blank else ""))))
    lowm = sorted({(r[CODE], r["Title"], r["Variant Price"], r["Variant Cost"]) for r in rows
                   if r["Command"] == "MERGE" and r["Variant Price"] / r["Variant Cost"] < brand["margin_floor"]})
    if lowm:
        out.append(dict(Check=f"MERGE live price clears {brand['margin_floor']}x at this season's cost", Result="WARN",
                        Detail="; ".join(f"{t} A${p:g} / A${c:g} = {p / c:.2f}x" for _, t, p, c in lowm)))
    skus = [r["Variant SKU"] for r in rows if r["Command"] != "FLAG"]
    new_skus = [s for s in skus if s in R.used_skus]   # a live variant's SKU may carry this season's prefix too
    dupe = [s for s, n in collections.Counter(skus).items() if n > 1]
    out.append(dict(Check="SKUs unique in the sheet (new ones skip the catalog's; finalize checks them against the "
                          "store again)", Result="FAIL" if dupe else "PASS",
                    Detail=f"{len(new_skus)} new SKUs ({min(new_skus, default='')}..{max(new_skus, default='')}); "
                           f"{len(dupe)} duplicated"))
    long_tags = sorted({r.get(TITLE_TAG) for r in new if len(r.get(TITLE_TAG) or "") > 60})
    out.append(dict(Check="title_tag <= 60 chars (the validator's own check never fires)", Result="WARN" if long_tags else "PASS",
                    Detail=f"{len(long_tags)} over 60" + (": " + " | ".join(long_tags[:8]) if long_tags else "")))
    by_title = collections.defaultdict(set)
    for r in new:
        by_title[r["Title"]].add(r[CODE])
    multi = {t: sorted(c) for t, c in by_title.items() if len(c) > 1}
    out.append(dict(Check="One manufacture code per NEW title (Matrixify groups NEW rows by Title)",
                    Result="FAIL" if multi else "PASS", Detail=str(multi) if multi else f"{len(by_title)} titles"))
    sale = sorted({f"{p['title']} (A${v['price']:g} vs compare-at A${v['compare_at']:g})"
                   for l in lines for p in [catalog.match(l["code"], brand.get("match_ignore") or "",
                                                          order_gender(l, brand)[0])[0]] if p is not None
                   for v in p["variants"] if (v["compare_at"] or 0) > (v["price"] or 0)})
    if sale:
        out.append(dict(Check="Carryover products currently marked down", Result="WARN",
                        Detail="; ".join(sale) + ". The draft carries full price; the PU-merge does not touch price."))
    return out
