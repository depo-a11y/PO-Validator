"""The OC steps for a caller with no command line (the Streamlit page), UI-free.

    draft(oc_path, catalog_path, brand_cfg, cart_path=None, history_paths=None, reader=None)
        -> (po_xlsx_bytes | None, review_df, checks); oc_path may be a list of the files of one order
    finalize(po_path, catalog_path, brand_cfg, when=None, vendors=None) -> (zip_bytes | None, checks, gate_errors_df)

Same steps as `python -m oc draft` and `python -m oc finalize`. Inputs are paths;
everything written goes to a temporary folder and comes back as bytes, so
nothing lands in the repo.

Two differences from the CLI, both for a hosted app:
- Past season POs. The brand config lists them as paths on one laptop. Here
  `history_paths` (uploaded files) replaces the config's list, and config paths
  that do not exist are skipped with a WARN check instead of a crash. A config
  from text (an upload or the app's secrets) never has its paths opened at all
  (see oc/brand.py). Either way a "Past season POs" check says what the Types
  and size runs of new styles were built from (never their prices).
- Bad inputs (an OC that fails its gates, a catalog missing columns, an
  unreadable linesheet) come back as FAIL checks rather than exceptions.

Brands saved in the app's secrets are offered only to a signed-in viewer on the
`oc_viewers` allowlist (secret_brands_for).

draft returns no workbook when a FAIL is one a reviewer cannot fix in the sheet
(see FIXABLE_IN_SHEET). finalize is all or nothing: any FAIL, no zip.

The OC reader is the brand config's `adapter` (otb or ai); `reader="ai"` forces the AI
reader for an otb brand whose layout changed. Nothing falls back from one reader to the
other on its own. Either way the Checks carry an "Order confirmation reader" row: INFO
for otb, WARN for AI (model, time, cost, and the instruction to check sizes by eye).
"""
import collections
import csv
import datetime
import importlib
import inspect
import io
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path

import openpyxl
import pandas as pd

from . import brand as brandm
from . import catalog as catm
from . import finalize as finalizem
from . import history as histm
from . import poxlsx
from .adapters.otb import NotLayout
from .util import cost_currency, currency_off, slug
from .draft import PRINTED_CHECK   # the page shows its WARN beside the draft

REPO = Path(__file__).resolve().parent.parent

# Draft FAILs that a reviewer clears by editing the PO (finalize checks each again).
# Matched as prefixes. Any other FAIL, including a check renamed later, stops the draft.
FIXABLE_IN_SHEET = (
    "NEW title does not collide with a live handle",
    "One manufacture code per NEW title",
    "Every NEW Type is in expected_tags.xlsx",
    "NEW rows clear the ",
    "Every NEW row has a retail price",
)

ZIP_MEMBERS = finalizem.OUTPUTS + ["finalize-checks.xlsx"]
HISTORY_CHECK = "Past season POs (Types and size runs)"
READER_CHECK = "Order confirmation reader"
CURRENCY_CHECK = "Order confirmation is in the brand's cost currency"
IDENTITY_CHECK = "Order confirmation is for the brand picked (issuer and label)"
TOTALS_CHECK = "Order confirmation totals printed by the brand"
NOTES_CHECK = "Order confirmation values the tool did not use"
SOURCE_CHECK = "Order source"
HOLD_CHECK = brandm.HOLD_CHECK
# A fixed reader's problem that is not a layout change: the arithmetic gates, a discount, a number format the reader
# will not guess, and a document the reader knows is not an order (thugclub: a commercial invoice, packing list or
# deposit proforma; sportlux: a payment request, or a confirmation printed twice). Every other problem (no
# confirmation found, a moved header, a quantity off its column) gets the hint to read the OC with AI. The sheet
# reader words its grand-total gate ": parsed ..., printed ..." and its number-format refusal "... number format
# (decimal mark ...)".
NOT_LAYOUT = re.compile(r": sizes sum | != line value |: its lines add up to |: parsed | is a payment request "
                        r"| line for line and total for total |discount|: number format: "
                        r"|number format \(|not an order confirmation", re.I)
GATE_CHECK = "Order confirmation passes its gates (parsed = printed)"
AI_HINT = ("If this is the right brand and its layout changed, tick 'Read the OC with AI' and build again "
           "(the box needs oc_supplier in the brand's config).")
LAYOUTS = {"otb": "the OTB layout (Maison Margiela, MM6)", "admilano": "the AD Milano layout (Ann Demeulemeester)",
           "adidas": "the adidas AG layout (Y-3, Willy Chavarria, RS, Wales Bonner, Song for the Mute)",
           "fog": "the Fear of God layout (FOG Essentials, Fear of God LLC)",
           "thugclub": "the THUG CLUB Corp. proforma invoice layout (Thug Club, Thug Club x Alpha Industries)",
           "joor": "the JOOR order print (any brand ordering through JOOR)",
           "p3m": "the \"#3xxxxxx\" ordering-platform layout (Willy Chavarria, Gosha Rubchinskiy, Maison MIHARA "
                  "YASUHIRO, Amiri)",
           "sportlux": "the Sportlux layout (Palm Angels)",
           "stoneisland": "the Sportswear Company S.p.A. layouts (Stone Island OC PDF and order export)",
           "richemont": "the Richemont order confirmation (Azzedine Alaïa)"}


def fixed_reader_row(name):
    return _check(READER_CHECK, "INFO", f"read by the built-in reader for {LAYOUTS[name]}, which reads the PDF's "
                                        "text by position; no AI was used")
RED_WARNING = "Types and size runs of new styles will rest on the catalog alone."
MISSING_ADVICE = ("Ask Colwyn to fix the brand file. Or upload every past season PO for this brand, not only the "
                  "missing ones: an upload replaces the brand config's whole list.")

SEASON_RE = re.compile(r"\b(S/S|F/W|A/W)\s*(\d{2})\b")
FILE_SEASON_RE = re.compile(r"(?<![A-Z])(SS|FW|AW)[\s_-]?(\d{2})(?!\d)", re.I)


def fails(checks):
    return [c for c in checks if c["Result"] == "FAIL"]


def blocking(checks):
    return [c for c in fails(checks) if not str(c["Check"]).startswith(FIXABLE_IN_SHEET)]


def _check(name, result, detail):
    return dict(Check=name, Result=result, Detail=detail)


SEASON_CHECK = "Season picked for this run"
PREFIX_CHECK = "SKU prefix for the season picked"
COST_CHECK = brandm.COST_CHECK


def season_rows(brand_cfg, cat):
    """FAIL rows when no draft can be made for the run's season: none picked (brand.with_season), one the catalog
    does not offer (catalog.offered_seasons: the store's own spellings, never a typed guess), or a season whose half
    the brand config has no SKU prefix for (that half stays parked). [] when it can."""
    season = brand_cfg.get("season")
    if not season:
        return [_check(SEASON_CHECK, "FAIL", "No season is picked for this run. Pick the season of this order: the "
                                             "draft writes it on every row, re-bought products included, and PU-merge "
                                             "moves each re-bought product to it.")]
    offered = cat.offered_seasons()
    if season not in offered:
        return [_check(SEASON_CHECK, "FAIL", f"{season} is not a season this catalog offers: "
                       + (f"{', '.join(offered)} (the seasons its products carry and the two after the newest). "
                          "Pick one of them." if offered else
                          "none, as no product in it carries a season in the store's spelling (S/S 27, F/W 26). "
                          "Make the catalog export again with the preset."))]
    if brandm.sku_prefix(brand_cfg)[0] is None:
        half = brandm.SEASON.fullmatch(season).group(1)
        return [_check(PREFIX_CHECK, "FAIL", f"The brand config has no SKU prefix for {half} seasons (none could be "
                                             f"derived from the brand's live SKUs), so new SKUs cannot be drafted for "
                                             f"{season}. Ask Colwyn.")]
    return []


def adapter(brand_cfg):
    """The reader module for the config's adapter: one of brand.ADAPTERS."""
    name = brand_cfg["adapter"]
    if name not in brandm.ADAPTERS:
        raise brandm.BrandError(f"unknown adapter '{name}'")
    return importlib.import_module(f".adapters.{name}", __package__)


def read_oc(oc_path, brand_cfg, reader=None, ai_factory=None):
    """The OC as docs, by the config's reader or `reader="ai"`. -> (docs | None, checks, info).

    docs None means a FAIL among the checks. info is the AI reader's (model, tokens, seconds, cost and its raw
    answer), None for a fixed reader. `ai_factory(key) -> client` replaces the Anthropic client (tests).
    Whatever the reader, an OC whose currency (normalised: otb prints "European Euro") is not the brand's
    cost_currency is refused. A config on hold (its `hold` reason) is refused before any reader runs."""
    held = brandm.hold_row(brand_cfg)
    if held:
        return None, [held], None
    if (reader or brand_cfg["adapter"]) == "ai":
        from .adapters import ai
        try:
            docs, warns, info = ai.read(oc_path, brand_cfg, factory=ai_factory)
        except ai.ReadRefused as e:
            return None, [ai.reader_check(e.info, refused=True)] + e.checks, e.info
        own = getattr(importlib.import_module(f".adapters.{brand_cfg['adapter']}", __package__), "doc_label", None) \
            if brand_cfg["adapter"] in brandm.FIXED else None
        if own:
            for d in docs:
                d["label"] = own(d)   # the brand's own reader's label rule, on what the AI read
        wrong = identity_problems(docs, brand_cfg, oc_path, issuer=False)
        if wrong:
            return None, [ai.reader_check(info, refused=True), _check(IDENTITY_CHECK, "FAIL", wrong)], info
        return docs, [ai.reader_check(info)] + warns, info
    try:
        reader_mod = adapter(brand_cfg)
    except brandm.BrandError as e:
        return None, [_check("Brand config names a known OC layout", "FAIL", str(e))], None
    own_row = getattr(reader_mod, "reader_row", None)
    row = _check(READER_CHECK, "INFO", own_row(brand_cfg)) if own_row else fixed_reader_row(brand_cfg["adapter"])
    hint = getattr(reader_mod, "LAYOUT_HINT", AI_HINT)
    try:
        docs = _parse(reader_mod, oc_path, brand_cfg)
    except Exception as e:
        problems = getattr(e, "problems", None) or [f"{type(e).__name__}: {e}"]
        return None, [row] + [_check(GATE_CHECK, "FAIL", p if isinstance(p, NotLayout) or NOT_LAYOUT.search(p)
                                                          else f"{p}. {hint}")
                              for p in problems], None
    off = currency_off(docs, cost_currency(brand_cfg), (brand_cfg or {}).get("bare_dollar"))
    if off:
        return None, [row, _check(CURRENCY_CHECK, "FAIL", currency_detail(off, brand_cfg))], None
    wrong = identity_problems(docs, brand_cfg, oc_path)
    if wrong:
        return None, [row, _check(IDENTITY_CHECK, "FAIL", wrong)], None
    warn = getattr(reader_mod, "reader_warnings", None)   # not "warnings": a reader may import that module
    extra = [_check(name, "WARN", detail) for name, detail in (warn(docs) if warn else [])]
    return docs, [row] + source_rows(brand_cfg) + identity_unchecked(docs, brand_cfg) + recomputed_rows(docs) \
        + note_rows(docs) + extra, None


FILES_CHECK = "Order confirmation files drafted as one order"
# A field of a confirmation that two files of one order print alike, and the brand config key that, when set, already
# checks it on every file (identity_problems; richemont's reader checks oc_customer).
SAME_ON_EVERY_FILE = (("issuer", "issuer", "oc_supplier"), ("label", "label", "oc_label"),
                      ("customer_number", "Customer Number", "oc_customer"), ("customer", "customer", "oc_customer"))


def read_ocs(oc_paths, brand_cfg, reader=None, ai_factory=None):
    """Several files of one order (Alaïa sends a season as three PDFs: ready-to-wear, bags, shoes) as one list of
    docs. -> (docs | None, checks). Each file is read by read_oc, with its own reader, gates, totals and identity
    checks, and each row it gives names the file, but the reader row: one per AI read (each is paid for), one for a
    built-in reader. docs None, with a FILES_CHECK FAIL saying why, when a file is refused, when two files differ on a
    field the brand config does not check (SAME_ON_EVERY_FILE: another brand or customer), or when one confirmation is
    in two files (its units would count twice). A config on hold: nothing is read."""
    held = brandm.hold_row(brand_cfg)
    if held:
        return None, [held]
    docs, checks, refused, files = [], [], [], []
    for path in oc_paths:
        name = os.path.basename(path)
        ds, rows, _ = read_oc(path, brand_cfg, reader, ai_factory)
        for c in rows:
            c = c if c["Check"] == READER_CHECK else dict(c, Detail=f"{name}: {c['Detail']}")
            if not (c["Check"] == READER_CHECK and c["Result"] == "INFO" and c in checks):
                checks.append(c)
        if ds is None:
            refused.append(name)
        else:
            files.append((name, ds))
            docs += ds
    read = "; ".join(f"{name} ({', '.join(str(d['doc']) for d in ds)})" for name, ds in files)
    if refused:
        return None, checks + [_check(FILES_CHECK, "FAIL", f"{_and(refused)} refused (the checks naming "
                                      f"{'it' if len(refused) == 1 else 'them'} say why), so nothing was drafted"
                                      + (f"; read: {read}" if read else ""))]
    wrong = []
    for key, what, pinned in SAME_ON_EVERY_FILE:
        printed = [(name, {str(d[key]) for d in ds if _identity(d.get(key))}) for name, ds in files]
        sets = [{_identity(v) for v in vs} for _, vs in printed if vs]
        if not _listed(brand_cfg.get(pinned)) and any(not a & b for i, a in enumerate(sets) for b in sets[i + 1:]):
            wrong.append(f"{what} " + "; ".join(f"{' and '.join(sorted(vs))} on {name}" for name, vs in printed if vs))
    where = collections.defaultdict(list)
    for name, ds in files:
        for d in ds:
            where[str(d["doc"])].append(name)
    twice = {doc: names for doc, names in where.items() if len(names) > 1}
    if wrong:
        return None, checks + [_check(FILES_CHECK, "FAIL", "the files are not one brand's order to one customer: "
                                      + "; ".join(wrong) + ". Draft each brand's confirmations on their own, with "
                                      "that brand picked")]
    if twice:
        return None, checks + [_check(FILES_CHECK, "FAIL", "; ".join(
            f"confirmation {doc} is in {_and(names)}" for doc, names in twice.items())
            + ": its units would count twice. Upload each confirmation once, the latest if it was sent again")]
    return docs, checks + [_check(FILES_CHECK, "INFO", f"{len(files)} files, {len(docs)} confirmations: {read}. "
                                  "Drafted together: one SKU sequence and one set of checks")]


def _identity(v):
    return re.sub(r"[\W_]+", "", str(v or "")).casefold()


def _and(names):
    return ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]


def ai_reads(checks):
    """The AI reads a draft's checks show were sent: one per file read by AI (each paid for, refused or not), each
    a row ai_read_sent counts."""
    return sum(1 for c in checks if ai_read_sent([c]))


def _parse(reader_mod, oc_path, brand_cfg):
    """The reader's parse_checked, given the brand config when it takes one (the sheet reader's column mapping)."""
    takes = "brand_cfg" in inspect.signature(reader_mod.parse_checked).parameters
    return reader_mod.parse_checked(oc_path, brand_cfg=brand_cfg) if takes else reader_mod.parse_checked(oc_path)


def _who(ds, docs):
    if len(ds) == len(docs) > 1:
        return f"all {len(ds)} confirmations"
    return ", ".join(ds[:5]) + (f" and {len(ds) - 5} more" if len(ds) > 5 else "")


def identity_unchecked(docs, brand_cfg):
    """A WARN row naming the documents whose brand nothing checked: the config names no oc_supplier, oc_label or
    oc_style_prefix and the reader found no other anchor in the file (d["identity"], e.g. the brand's EAN prefix on
    every EAN)."""
    if any(_listed(brand_cfg.get(k)) for k in ("oc_supplier", "oc_label", "oc_style_prefix")):
        return []
    ds = [d["doc"] for d in docs if not d.get("identity")]
    if not ds:
        return []
    vendor = brand_cfg.get("vendor")
    return [_check(IDENTITY_CHECK, "WARN", f"NOT checked for {_who(ds, docs)}: the brand config names no issuer "
                   f"(oc_supplier) or label (oc_label), and the file carries nothing else the tool can check. An "
                   f"order confirmation from another brand in the same layout would be drafted as {vendor}: make sure "
                   f"this file is {vendor}'s.")]


def source_rows(brand_cfg):
    """A WARN row when the brand config says the file is not the brand's own order confirmation (source_kind)."""
    kind = brand_cfg.get("source_kind")
    return [_check(SOURCE_CHECK, "WARN", f"{kind}: not an order confirmation from the brand. Nothing in it is confirmed "
                   "by the brand: confirm the lines, quantities and prices with the supplier before ordering.")] \
        if kind else []


def note_rows(docs):
    """A WARN row for what a reader read but did not use (d["notes"]), e.g. an RRP that differs by size."""
    notes = [n for d in docs for n in d.get("notes") or []]
    return [_check(NOTES_CHECK, "WARN", "; ".join(notes))] if notes else []


def recomputed_rows(docs):
    """A WARN row when a reader recomputed totals, line values or line quantities the brand config does not read
    from the file (d["recomputed"]): the gates then had nothing printed to compare with."""
    groups = {}
    for d in docs:
        if d.get("recomputed"):
            groups.setdefault(" and ".join(d["recomputed"]), []).append(d["doc"])
    if not groups:
        return []
    return [_check(TOTALS_CHECK, "WARN", "Recomputed from the lines, so nothing printed checked them: "
                   + "; ".join(f"{what} for {_who(ds, docs)}" for what, ds in groups.items())
                   + ". Compare the units and value with the brand's PDF or invoice of this order.")]


def _listed(v):
    return [] if not v else [v] if isinstance(v, str) else list(v)


def identity_problems(docs, brand_cfg, oc_path, issuer=True):
    """'' when every document is from the config's oc_supplier and oc_label and every line's style starts with one of
    its oc_style_prefix (each checked only when the config sets it), else what was read against what the brand
    accepts. A reader that does not parse its issuer (otb) passes when one of the oc_supplier names is printed on the
    document's pages. oc_style_prefix tells apart brands sold by one agency, which share its issuer. A document whose
    reader says its layout prints no issuer (issuer_printed False) is held to oc_label instead, and refused when the
    config names none."""
    from .adapters import ai
    names, labels = _listed(brand_cfg.get("oc_supplier")), _listed(brand_cfg.get("oc_label"))
    prefixes = tuple(_listed(brand_cfg.get("oc_style_prefix")))
    out, pages = [], None
    for d in docs:
        if issuer and names and d.get("issuer_printed") is False:   # a layout that prints no issuer (an ERP export)
            if not labels:
                out.append(f"{d['doc']} prints no issuer and the brand config names no oc_label to check instead")
        elif issuer and names:
            got = d.get("issuer")
            if got is None:
                pages = pages if pages is not None else (ai.pdf_pages(oc_path) or [])
                hay = ai.Haystack("\n".join(pages[p - 1] for p in d.get("pages") or range(1, len(pages) + 1)
                                            if 1 <= p <= len(pages)))
                ok, got = any(hay.has(n) for n in names), "none of those names on its pages"
            else:
                ok = ai.suppliers_match(got, names)
            if not ok:
                out.append(f"{d['doc']} is from {got!r}, not {' or '.join(names)}")
        if labels and not ai.suppliers_match(d.get("label"), labels):
            out.append(f"{d['doc']} is for label {d.get('label') or 'none the reader could find'!r}, "
                       f"not {' or '.join(labels)}")
        out += d.get("identity_problems") or []   # a reader's own anchor, e.g. the brand's EAN prefix
        off = [str(l.get("style")) for l in d.get("lines") or [] if not str(l.get("style") or "").startswith(prefixes)]
        if prefixes and off:
            out.append(f"{d['doc']} has {len(off)} style(s) not starting {' or '.join(prefixes)} ({', '.join(off[:3])})")
    if not out:
        return ""
    return ("; ".join(out) + f". The brand picked is {brand_cfg.get('vendor')} ({brand_cfg.get('_name', 'brand')}). "
            "Check you picked the right brand; nothing was drafted. If the brand is not in the list yet, see 'My "
            "brand is not in the list' under the brand picker.")


def ai_read_sent(checks):
    """True when a draft's checks show a request reached the AI service (it is paid for, refused or not)."""
    return any(c["Check"] == READER_CHECK and c["Result"] == "WARN" and str(c["Detail"]).startswith("read by AI")
               for c in checks)


def currency_detail(off, brand_cfg):
    return (f"{'; '.join(off)}, but the brand's cost currency is {cost_currency(brand_cfg)}. "
            "Check you picked the right brand and document.")


def cart_supported():
    try:
        from . import cart
    except ImportError:
        return False
    return hasattr(cart, "load") and hasattr(cart, "CartError")


def _core():
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    import validator_core
    return validator_core


# ---- naming --------------------------------------------------------------------
def now():
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("Australia/Melbourne"))
    except Exception:
        return datetime.datetime.now()


def file_prefix(brand_cfg, when=None):
    """'2026-11-09-1432-margiela-ss27-': Melbourne date and time, brand, season.

    The time keeps two runs on one day from sharing file names. The prefix without its
    trailing '-' is the run id (finalize.run_id) that every file of one run carries."""
    when = when or now()
    season = re.sub(r"[^a-z0-9]", "", str(brand_cfg["season"]).lower())
    return f"{when:%Y-%m-%d-%H%M}-{slug(brand_cfg.get('_name') or brand_cfg['vendor'])}-{season}-"


def zip_name(prefix):
    return prefix + "uploads.zip"


def source_part(source):
    """'from-cart-<session>-' for a PO drafted from a cart ('cart <session>'), else ''."""
    return f"from-{slug(source)}-" if source else ""


def draft_file(brand_cfg, checks, when=None):
    """The draft's file name: a draft from a cart says so ('...-from-cart-<session>-PO-draft.xlsx')."""
    m = next((re.match(r"UNCONFIRMED: from (cart .+?)(?:, signed [^,]+)?, not an order confirmation", str(c["Detail"]))
              for c in checks if c["Check"] == READER_CHECK), None)
    return file_prefix(brand_cfg, when) + source_part(m.group(1) if m else None) + "PO-draft.xlsx"


def run_prefix(po_path, brand_cfg, when=None):
    """The run's file-name prefix: a PO drafted from a cart carries 'from-cart-<session>-' (read off its header). Its
    season is the one picked, else the one the PO's rows carry (finalize checks the two agree)."""
    from .cartorder import unconfirmed_session
    if not brand_cfg.get("season"):
        brand_cfg = dict(brand_cfg, season=finalizem.po_season(po_path))
    return file_prefix(brand_cfg, when) + source_part(unconfirmed_session(po_path))


# ---- past season POs -----------------------------------------------------------
def season_key(label):
    m = SEASON_RE.search(str(label or "").upper())
    return (int(m.group(2)), 0 if m.group(1) == "S/S" else 1) if m else None


def paths_ignored(brand_cfg):
    """True for a config from text: it names past POs, but their paths are never opened."""
    return bool(brand_cfg.get("history_files")) and not brand_cfg.get("history")


def history_status(brand_cfg):
    """(present, missing): the config's past POs found on this computer and not found.
    Every past PO of a config from text counts as missing."""
    if paths_ignored(brand_cfg):
        return [], list(brand_cfg["history_files"])
    hist = brand_cfg.get("history") or []
    return ([h for h in hist if os.path.exists(h["path"])],
            [h for h in hist if not os.path.exists(h["path"])])


def label_upload(path, brand_cfg):
    """Season label for an uploaded past PO: the config's label for a file of the same name,
    else the most common value of its season column, else a season in its file name."""
    base = os.path.basename(path)
    named = brand_cfg.get("history_files") or [dict(label=h["label"], file=os.path.basename(h["path"]))
                                               for h in brand_cfg.get("history") or []]
    for h in named:
        if h["file"] == base:
            return h["label"], "brand config"
    seasons = collections.Counter()
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        it = wb.worksheets[0].iter_rows(values_only=True)
        hdr = [str(h).strip() if h is not None else None for h in next(it, ())]
        if poxlsx.SEASON in hdr:
            i = hdr.index(poxlsx.SEASON)
            for r in it:
                v = r[i] if i < len(r) else None
                if season_key(v):
                    seasons[str(v).strip()] += 1
    finally:
        wb.close()
    if seasons:
        return seasons.most_common(1)[0][0], "season column"
    m = FILE_SEASON_RE.search(base)
    if m:
        return f"{dict(SS='S/S', FW='F/W', AW='A/W')[m.group(1).upper()]} {m.group(2)}", "file name"
    return None, None


def plan_history(brand_cfg, history_paths=None):
    """The {label, path} list the draft uses, newest first, and the check row that says so."""
    if history_paths:
        items, unlabelled = [], []
        for p in history_paths:
            label, how = label_upload(p, brand_cfg)
            if label is None:
                unlabelled.append(os.path.basename(p))
                label = Path(p).stem
            items.append(dict(label=label, path=p))
        items.sort(key=lambda h: season_key(h["label"]) or (-1, -1), reverse=True)
        detail = f"{len(items)} uploaded, used instead of the brand config's list"
        if unlabelled:
            return items, _check(HISTORY_CHECK, "WARN", detail + f"; no season found in {', '.join(unlabelled)}, "
                                                            "so they are read last")
        return items, _check(HISTORY_CHECK, "INFO", detail)
    present, missing = history_status(brand_cfg)
    if paths_ignored(brand_cfg):
        return [], _check(HISTORY_CHECK, "WARN",
                          f"the brand config names {len(missing)} ({', '.join(h['label'] for h in missing)}), but a "
                          "config from an upload or the app's secrets never opens files on the server. "
                          f"{RED_WARNING} Upload all of them as past season POs to fix this.")
    if missing:
        return present, _check(HISTORY_CHECK, "WARN",
                               f"{len(missing)} of {len(missing) + len(present)} in the brand config are not on this "
                               f"computer ({', '.join(h['label'] for h in missing)}). {RED_WARNING} {MISSING_ADVICE}")
    if not present:
        return [], _check(HISTORY_CHECK, "WARN", f"none in the brand config and none uploaded. {RED_WARNING}")
    return present, _check(HISTORY_CHECK, "INFO", f"{len(present)} from the brand config")


def _history_detail(check, hist):
    seasons = [(label, len(rows)) for label, rows in hist.seasons]
    empty = [label for label, n in seasons if not n]
    check = dict(check, Detail=check["Detail"] + ": " + ", ".join(f"{label} ({n} rows)" for label, n in seasons)
                 if seasons else check["Detail"])
    if empty:
        check.update(Result="WARN", Detail=check["Detail"] + f". No manufacture codes in {', '.join(empty)}: "
                                                             "is that a PO buy sheet?")
    return check


# ---- who may use the brands saved in the app ---------------------------------------
def secret_brands_for(table, viewers, email):
    """({name: config}, reason): the brands saved in the app's secrets that this viewer may use.

    Offered only when an `oc_viewers` allowlist exists and the viewer's sign-in email is on
    it (case-insensitive, whole addresses). Otherwise no brands, and `reason` says why."""
    if not table:
        return {}, None
    if isinstance(viewers, str):
        viewers = [viewers]
    allowed = {str(v).strip().lower() for v in viewers or [] if str(v).strip()}
    if not allowed:
        return {}, "no viewer allowlist (oc_viewers) is set in the app's secrets"
    if not email or not str(email).strip():
        return {}, "you are not signed in"
    if str(email).strip().lower() not in allowed:
        return {}, f"{email} is not on the viewer allowlist"
    return dict(table), None


# ---- the agent jobs ----------------------------------------------------------------
def agent_ready():
    """True when the app has an API key, so the AI title drafting box and the AI explanation are offered."""
    from .adapters import ai
    return bool(ai.api_key())


def titles_ran(checks):
    """True when a draft's checks show the AI title job ran (the page counts it against its session cap)."""
    from .agent import titles
    return any(c["Check"] == titles.CHECK for c in checks)


def describe_ran(checks):
    """True when a draft's checks show the AI description job sent a request (the page counts it against its session
    cap); a run that sent nothing, a held config's or one with nothing to ask, is not counted."""
    from .agent import describe
    return any(c["Check"] == describe.CHECK and describe.NOTHING_SENT not in str(c["Detail"]).lower() for c in checks)


def explain_draft(oc_path, checks, brand_cfg, ai_factory=None):
    """A refused draft explained in plain English: None with no key (nothing sent), else the record from
    agent.explain.explain. Reads the PDF and a copy of the checks; changes neither. A config on hold: nothing read
    or sent."""
    from .agent import explain
    held = explain.held(brand_cfg)
    if held:
        return held
    req, valid = explain.draft_request(oc_path, checks, brand_cfg)
    return explain.explain(req, valid, ai_factory)


def explain_finalize(po_path, checks, brand_cfg, ai_factory=None):
    """A refused finalize explained: as explain_draft, from the PO rows the failing checks name."""
    from .agent import explain
    held = explain.held(brand_cfg)
    if held:
        return held
    req, valid = explain.finalize_request(po_path, checks, brand_cfg)
    return explain.explain(req, valid, ai_factory)


# ---- step 1 --------------------------------------------------------------------
def draft(oc_path, catalog_path, brand_cfg, cart_path=None, history_paths=None, reader=None, ai_factory=None,
          prior_path=None, ai_titles=False, ai_describe=False, order_exports=None):
    """OC + catalog (+ linesheet, + past POs) -> (draft PO xlsx bytes | None, Review DataFrame, checks).

    oc_path None with a cart_path drafts from the selling-session cart before the OC exists (oc/cartorder.py:
    UNCONFIRMED). oc_path a list of several files of one order (read_ocs) drafts them as one PO; a list of one is
    that path. prior_path, a PO drafted before (from the cart), adds a Changes sheet: what the OC changed.
    `ai_titles` lets AI redraft NEW titles, colour words and colour family (oc/agent/titles.py); it does nothing
    when the app has no API key. `ai_describe` lets AI add prose to the house descriptions the tool drafts
    (oc/agent/describe.py), likewise. `order_exports`, a list of the brand's MAIN and PRE order export files
    (oc/orderexport.py), give the product facts the OC does not print; one that cannot be read or fails its Summary
    gate stops the draft."""
    from . import draft as draftm
    if isinstance(oc_path, (list, tuple)):   # one file drafts exactly as its path alone; several as one order
        oc_path = (oc_path[0] if len(oc_path) == 1 else list(oc_path)) if oc_path else None
    empty = pd.DataFrame()
    core = _core()
    try:
        items, hcheck = plan_history(brand_cfg, history_paths)
        hist = histm.load(items, brand_cfg["vendor"])
    except Exception as e:
        return None, empty, [_check(HISTORY_CHECK, "FAIL", f"could not read a past PO: {type(e).__name__}: {e}")]
    pre = [_history_detail(hcheck, hist)]
    try:
        cat = catm.load(catalog_path, brand_cfg["vendor"])
    except catm.VendorError as e:
        return None, empty, pre + [_check(catm.VENDOR_CHECK, "FAIL", str(e))]
    except catm.CatalogError as e:
        return None, empty, pre + [_check("Catalog export has the columns the tool needs", "FAIL", str(e))]
    except (UnicodeDecodeError, csv.Error) as e:
        return None, empty, pre + [_check("Catalog export is a Matrixify CSV", "FAIL", f"{type(e).__name__}: {e}")]
    bad = season_rows(brand_cfg, cat)
    if bad:
        return None, empty, pre + bad
    _, problem = brandm.season_cost(brand_cfg)   # a season the map lacks holds before anything is read
    if problem:
        return None, empty, pre + [_check(COST_CHECK, "FAIL", problem)]
    cart = None
    if oc_path is None:
        from . import cartorder
        docs, rchecks, cart = cartorder.read_order(cart_path, brand_cfg) if cart_path else \
            (None, [_check(READER_CHECK, "FAIL", "no order confirmation and no cart to draft from")], None)
    elif isinstance(oc_path, list):
        docs, rchecks = read_ocs(oc_path, brand_cfg, reader, ai_factory)
    else:
        docs, rchecks, _ = read_oc(oc_path, brand_cfg, reader, ai_factory)
    pre += rchecks
    if docs is None:
        return None, empty, pre
    costed, problem = brandm.costed(brand_cfg, docs=docs)
    if problem:
        return None, empty, pre + [_check(COST_CHECK, "FAIL", problem)]
    brand_cfg = costed
    if brandm.session_note(brand_cfg):
        pre.append(_check(COST_CHECK, "INFO", brandm.session_note(brand_cfg)))
    if cart_path and cart is None:
        try:
            from . import cart as cartm
        except ImportError:
            return None, empty, pre + [_check("Linesheet/cart export can be read", "FAIL",
                                              "this version of the tool cannot read a linesheet yet; "
                                              "build the draft without one")]
        try:
            cart = cartm.load(cart_path)
        except cartm.CartError as e:
            return None, empty, pre + [_check("Linesheet/cart export can be read", "FAIL", str(e))]
    exports = None
    if order_exports:
        from . import orderexport
        exports, echecks = orderexport.load(order_exports, brand_cfg)
        pre += echecks
        if exports is None:
            return None, empty, pre
    tags = core.load_tag_lookup(str(REPO / "expected_tags.xlsx"))
    from . import cartorder
    prior = cartorder.read_prior(prior_path) if prior_path else None
    if prior and "fail" in prior:
        return None, empty, pre + [prior["fail"]]
    titler = None
    if ai_titles:
        from .agent import titles

        def titler(pending, R):
            return titles.run(pending, R, factory=ai_factory)
    describer = None
    if ai_describe:
        from .agent import describe

        def describer(pending, R):
            return describe.run(pending, R, factory=ai_factory)
    rows, review, checks, fills = draftm.build(docs, brand_cfg, cat, hist, tags, cart=cart, titler=titler,
                                               describer=describer, exports=exports,
                                               prior_prices=prior["typed"] if prior else None)
    extra = None
    if prior:
        extra, check = cartorder.prior_sheet(prior, docs, brand_cfg, cat)
        checks.append(check)
    checks = pre + checks
    header, rows, review, fills = cartorder.as_written(docs, poxlsx.PO_HEADER, rows, review, fills)
    with tempfile.TemporaryDirectory(prefix="oc-draft-") as tmp:
        out = os.path.join(tmp, "PO-draft.xlsx")
        poxlsx.write_po(out, header, rows, review, checks, fills, brand=brand_cfg,
                        currency=cost_currency(brand_cfg), extra=extra)
        data = Path(out).read_bytes()
    return (None if blocking(checks) else data), pd.DataFrame(review), checks


# ---- step 2 --------------------------------------------------------------------
def finalize(po_path, catalog_path, brand_cfg, when=None, vendors=None):
    """Checked PO -> (zip of the upload and delivery files | None, checks, PU-new gate errors).

    All or nothing: if any check FAILs there is no zip at all. `when` names the run: pass the
    same value to zip_name(file_prefix(brand_cfg, when)) so the zip carries the run id too. A config on hold is
    refused before anything is read. `vendors` is the vendor checker (oc/vendors.py); None reads the app's
    secrets file and the environment."""
    held = brandm.hold_row(brand_cfg)
    if held:
        return None, [held], pd.DataFrame()
    prefix = run_prefix(po_path, brand_cfg, when)
    with tempfile.TemporaryDirectory(prefix="oc-finalize-") as tmp:
        try:
            cat = catm.load(catalog_path, brand_cfg["vendor"])
        except catm.VendorError as e:
            return None, [_check(catm.VENDOR_CHECK, "FAIL", str(e))], pd.DataFrame()
        except catm.CatalogError as e:
            return None, [_check("Catalog export has the columns the tool needs", "FAIL", str(e))], pd.DataFrame()
        try:
            checks = finalizem.run(po_path, brand_cfg, cat, os.path.join(tmp, prefix), vendors)
        except Exception as e:
            return None, [_check("The PO can be read", "FAIL", f"{type(e).__name__}: {e}")], pd.DataFrame()
        checks = [dict(c, Detail=str(c["Detail"]).replace(tmp + os.sep, "")) for c in checks]
        report = os.path.join(tmp, prefix + "PU-new-VALIDATION_ERRORS_REPORT.xlsx")
        errors = pd.read_excel(report) if os.path.exists(report) else pd.DataFrame()
        if fails(checks):
            return None, checks, errors
        finalizem.save_checks(os.path.join(tmp, prefix + "finalize-checks.xlsx"), checks, prefix)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name in ZIP_MEMBERS:
                p = os.path.join(tmp, prefix + name)
                if os.path.exists(p):
                    z.write(p, prefix + name)
        return buf.getvalue(), checks, errors
