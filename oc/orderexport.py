"""Order exports: the brand's own export of what was ordered in a season, e.g. NuORDER's "Order Data" .xlsx, read for
the product facts an order confirmation does not print (Colwyn, 2026-12-01: "some brands do not have all product info
on OC so we may have to go into MAIN and PRE folders to source it"). Several files per run: the season's MAIN order
and its PRE order, one file per division (bags, shoes, ready-to-wear).

What an export gives a NEW product, shaded amber with its file and row in the Review sheet (source "order export"): its
Name (a NEW title's product words; only a live product of the same style and fabric comes first), Division/Department
(the gender, from a word such as WOMAN or MEN; 'PRET A PORTER' names none), Category/Subcategory (the Type, through the
brand's subcategory_types or product_class_types, with the gender in front), Color (the colour words and colour family;
the brand's colour_spelling respells it, 'Noir: Black') and its sizes (the run of a style no live product or past PO
gives one). Its M.S.R.P. is the brand's RRP: a NEW product's price only when the export prints it in AUD; in any other
currency the Review names it and the price stays blank. The rows are cart rows (oc/cart.py's shape) carrying their own
file and row, so draft.build and the Resolver read them exactly as they read a cart (a cart's row comes first).

What it never gives: codes, sizes ordered, quantities or prices. The OC is the authority for what was bought. A line an
export prints and no uploaded OC carries is never drafted: an INFO check and the Review list it ('on <file> row n, not
on any uploaded OC'; the PRE files are the usual case). Where an export disagrees with the OC on wholesale, a size's
quantity or the colour name the OC prints, the OC's is used and a WARN lists each case. An OC line no export joins
takes nothing from them, and the Review says so.

The join: the brand's join_key over the export's Style Number and the code part of its Color Code ('A1 - NOIR' is A1),
for {colour} and {colour_code} alike (the export prints the code itself; {fabric} is empty). Exact only: an OC style one
character off an export's (the same colour code) is a WARN naming both and is not joined, unless the brand config's
export_styles translates it (OC style: the style the exports print), which is an INFO.

One style+colour in two exports (MAIN and PRE): the row whose Season is the run's season is used, else the first
uploaded, and a field they disagree on is a WARN. Twice in one file: the first row is used, a WARN.

Formats, told apart by detect(): NuORDER's Order Data (a sheet headed Season, Color, Color Code, Style Number, Name,
Size 1, Qty 1, ...; Size n / Qty n / Size price n per size). Its Summary tab ("THIS TAB IS INFORMATIONAL ONLY") is the
gate: its Total Units and Order Total must equal the rows' when Excel saved values, and, as NuORDER writes them
(formulas never calculated), must sum exactly the data sheet's rows of its Total Units and Total Price columns. A file
that is not an export the tool knows, a quantity that is not a whole number, or a Summary that disagrees: a FAIL
naming the file, and no draft.
"""
import collections
import io
import re
import warnings
from pathlib import Path

from .adapters.sheet import UNCACHED, Uncached, blank, number
from .brand import DEFAULT_JOIN_KEY, JOIN_TOKEN
from .brand import code_for
from .cart import GENDER, _text
from .resolve import EXPORT
from .util import cost_currency, iso_currency, money, norm_code, norm_size, size_match, sort_sizes

READ_CHECK = "Order export can be read"
TOTALS_CHECK = "Order export totals reproduced (rows = its Summary tab)"
MATCH_CHECK = "Order exports match this OC"
OC_ONLY_CHECK = "OC codes in no order export"
EXPORT_ONLY_CHECK = "Order export lines not on any uploaded OC (never drafted)"
NEAR_CHECK = "Order export style one character off an OC style (not joined)"
TRANSLATED_CHECK = "Joined by export_styles (the OC's style, as the order export prints it)"
DISAGREE_CHECK = "Order export disagrees with the OC (the OC's is used)"
CONFLICT_CHECK = "Order exports disagree on one style+colour"
DUP_CHECK = "One order export row per style+colour in a file"
REVIEW_COLUMN = "Order export"

NUORDER = "NuORDER Order Data"
NUORDER_HEAD = ("Season", "Color", "Color Code", "Style Number", "Name", "Size 1", "Qty 1")
SUMMARY = (("Total Units", "units"), ("Order Total", "value"))
RANGE = re.compile(r"(?:'((?:[^']|'')+)'|([A-Za-z0-9_.]+))!\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)")
# The descriptive fields two exports of one style+colour are compared on.
FIELDS = (("Name", "style_name"), ("Color", "colour_raw"), ("Division/Department", "gender_raw"),
          ("Category", "category"), ("Subcategory", "subcategory"), ("M.S.R.P.", "rrp"), ("Wholesale", "wholesale"))
NEAR_MIN = 6   # styles shorter than this are never called near misses: too many one-character neighbours


class ExportError(Exception):
    """problems: [(check name, detail)], a FAIL each."""

    def __init__(self, problems):
        self.problems = [(READ_CHECK, problems)] if isinstance(problems, str) else problems
        super().__init__("; ".join(d for _, d in self.problems[:5]))


# ---- reading one file ----------------------------------------------------------------------------------------------
def _workbooks(path):
    import openpyxl
    data = Path(path).read_bytes()
    if data[:4] != b"PK\x03\x04":
        raise ExportError("not an .xlsx workbook (an order export is the .xlsx its ordering platform exports)")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")   # openpyxl drops the export's pictures; the cells are what count
            return (openpyxl.load_workbook(io.BytesIO(data), data_only=True),
                    openpyxl.load_workbook(io.BytesIO(data), data_only=False))
    except Exception as e:
        raise ExportError(f"cannot be opened as an .xlsx workbook: {type(e).__name__}: {e}") from None


def _grid(ws, fws):
    """The sheet's rows, a formula cell with no saved value read as UNCACHED (never as blank)."""
    return [[UNCACHED if v.value is None and f.data_type == "f" else v.value for v, f in zip(vrow, frow)]
            for vrow, frow in zip(ws.iter_rows(), fws.iter_rows())]


def _nuorder(wb):
    """(sheet, header) of the NuORDER Order Data sheet, else (None, None)."""
    for ws in wb.worksheets:
        head = [_text(v) for v in next(ws.iter_rows(max_row=1, values_only=True), ())]
        if all(h in head for h in NUORDER_HEAD):
            return ws, head
    return None, None


FORMATS = ((NUORDER, _nuorder),)   # a JOOR export is the next to add: (name, finder)


def detect(wb):
    """(format name, sheet, header) of the first format whose sheet the workbook holds, else None."""
    for name, find in FORMATS:
        ws, head = find(wb)
        if ws is not None:
            return name, ws, head
    return None


def season_of(raw):
    """A NuORDER season as the store spells it: '99S' -> 'S/S 99', '99W' or '99F' -> 'F/W 99'; None for 'CARRY OVER'."""
    m = re.fullmatch(r"(\d{2})\s*([SWF])", _text(raw).upper())
    return f"{'S/S' if m.group(2) == 'S' else 'F/W'} {m.group(1)}" if m else None


def gender_of(*names):
    """MEN or WOMEN from the first word of a Division or Department that names one ('SHOES WOMAN'), else None."""
    for t in names:
        for w in re.split(r"[^A-Z]+", _text(t).upper()):
            if w in GENDER:
                return GENDER[w]
    return None


def house_colour(colour):
    """'GRIS PALE 9' -> 'Gris Pale 9', "TERRE D'OCRE" -> "Terre D'Ocre": an export's capitals as title words."""
    return re.sub(r"(^|[\s/'-])(\w)", lambda m: m.group(1) + m.group(2).upper(), _text(colour).lower())


def key_for(brand, style, colour_code):
    """The store's manufacture_code for an export row, by the brand's join_key: {style} the Style Number, {colour} and
    {colour_code} the printed colour code, {fabric} empty."""
    vals = dict(style=style, fabric="", colour=colour_code, colour_code=colour_code)
    return norm_code(JOIN_TOKEN.sub(lambda m: vals[m.group(1)], (brand or {}).get("join_key") or DEFAULT_JOIN_KEY))


def _money_col(col, pattern):
    """(header, index, currency) of the first header matching 'Wholesale (EUR)'-style `pattern`, else (None,)*3."""
    for h, i in col.items():
        m = re.fullmatch(pattern, h)
        if m:
            return h, i, m.group(1)
    return None, None, None


def _letter(i):
    from openpyxl.utils import get_column_letter
    return get_column_letter(i + 1)


def read(path, brand, label=None):
    """One export as {label, format, rows, units, value, currency, summary: (what its Summary says, checked)}. Raises
    ExportError with every problem found. `label` names the file in every check and Why (default its name)."""
    label = label or Path(path).name
    try:
        wb, fwb = _workbooks(path)
    except ExportError as e:
        raise ExportError(f"{label}: {e}") from None
    found = detect(wb)
    if found is None:
        raise ExportError(f"{label}: no sheet headed {', '.join(NUORDER_HEAD)} (NuORDER's Order Data export); this "
                          "tool reads no other order export yet")
    fmt, ws, head = found
    col = {}
    for i, h in enumerate(head):
        if h and h not in col:
            col[h] = i
    wh_head, _, wh_cur = _money_col(col, r"Wholesale \((\w+)\)")
    rrp_head, _, rrp_cur = _money_col(col, r"M\.?S\.?R\.?P\.? \((\w+)\)")
    sizes_k = []
    while f"Size {len(sizes_k) + 1}" in col:
        sizes_k.append(len(sizes_k) + 1)
    translate = {v: k for k, v in ((brand or {}).get("export_styles") or {}).items()}
    grid = _grid(ws, fwb[ws.title])
    rows, problems, last = [], [], 1
    units = value = 0

    for r, row in enumerate(grid[1:], 2):
        def g(name):
            i = col.get(name)
            return row[i] if i is not None and i < len(row) else None

        style, cc = _text(g("Style Number")), _text(g("Color Code"))
        if not style and not cc:
            continue
        last = r
        if not style or not cc:
            problems.append(f"{label} row {r}: no {'Style Number' if not style else 'Color Code'}")
            continue
        code_part, _, name_part = cc.partition(" - ")
        wholesale = _amount(g(wh_head))
        sizes, offered, line = {}, [], 0.0
        for k in sizes_k:
            s, q, p = g(f"Size {k}"), g(f"Qty {k}"), g(f"Size price {k}")
            if isinstance(s, Uncached):
                problems.append(f"{label} row {r} {style}: Size {k} is a formula with no saved value")
                continue
            if blank(s):
                if not blank(q):
                    problems.append(f"{label} row {r} {style}: a quantity under Qty {k}, which has no Size {k}")
                continue
            size = norm_size(_text(s))
            offered.append(size)
            try:
                n = number(q, ".")
            except ValueError as e:
                problems.append(f"{label} row {r} {style} size {size}: {e}")
                continue
            if not n:
                continue
            if n < 0 or n != int(n):
                problems.append(f"{label} row {r} {style} size {size}: quantity {n:g} is not a whole number")
                continue
            if size in sizes:
                problems.append(f"{label} row {r} {style}: size {size} has quantities in two columns")
                continue
            try:
                price = number(p, ".")
            except ValueError:
                price = None
            price = wholesale if price is None else price
            if price is None:
                problems.append(f"{label} row {r} {style} size {size}: units but no Size price {k} or Wholesale")
                continue
            sizes[size] = int(n)
            line += n * price
        printed = norm_code(style)
        own = translate.get(printed, printed)
        season_raw = _text(g("Season"))
        division, department = _text(g("Division")), _text(g("Department"))
        colour_raw = _text(g("Color")) or name_part.strip()
        rows.append(dict(
            code=key_for(brand, own, code_part.strip()), row=r, label=label, source=EXPORT, format=fmt,
            where=f"{label} row {r}" + (f" ({season_raw})" if season_raw else ""),
            style_name=_text(g("Name")), model=own, printed_style=printed, fabric="", colour_code=code_part.strip(),
            colour=house_colour(colour_raw), colour_raw=colour_raw, gender=gender_of(division, department),
            gender_raw=" / ".join(dict.fromkeys(x for x in (division, department) if x)), collection=division,
            category=_text(g("Category")), subcategory=_text(g("Subcategory")), materials="", made_in="",
            made_in_raw="", size_grid=offered, available_sizes=offered, wholesale=wholesale, currency=wh_cur,
            rrp=_amount(g(rrp_head)) or None,
            rrp_currency=iso_currency(rrp_cur), rrp_label=rrp_head, season=season_of(season_raw),
            season_raw=season_raw, sizes=sizes, qty=sum(sizes.values()), value=round(line, 2)))
        units += sum(sizes.values())
        value += line
    if not rows and not problems:
        problems.append(f"{label}: sheet '{ws.title}' has an order export header but no style+colour rows under it")
    _, tp_i, _ = _money_col(col, r"Total Price \((\w+)\)")
    summary, wrong = _summary(label, wb, fwb, ws.title, last, units, value, wh_cur,
                              {"units": col.get("Total Units"), "value": tp_i})
    if problems or wrong:
        raise ExportError([(READ_CHECK, x) for x in problems] + [(TOTALS_CHECK, x) for x in wrong])
    return dict(label=label, format=fmt, rows=rows, units=units, value=round(value, 2), currency=wh_cur,
                summary=summary)


def _amount(v):
    """A money cell as a float; None when blank or a formula with no saved value."""
    return None if isinstance(v, Uncached) else money(v)


def _summary(label, wb, fwb, data, last, units, value, cur, cols):
    """(what the Summary tab says of the rows, [problems]). Its Total Units and Order Total, where Excel saved a value,
    must equal the rows'; where it saved only the formula (NuORDER does), the formula must sum the data sheet's own
    Total Units / Total Price column over exactly rows 2 to the last row. No Summary, or no total on it: nothing to
    check, said."""
    ws = next((w for w in wb.worksheets if w.title.strip().casefold() == "summary"), None)
    if ws is None:
        return (f"{label}: no Summary tab, so nothing printed checks its rows", False), []
    got = {}
    for vrow, frow in zip(ws.iter_rows(), fwb[ws.title].iter_rows()):
        name = _text(vrow[0].value) if vrow else ""
        for head, what in SUMMARY:
            if name == head and len(vrow) > 1:
                got[what] = (vrow[1].value, frow[1].value)
    said, wrong = [], []
    mine = dict(units=units, value=round(value, 2))
    for head, what in SUMMARY:
        if what not in got or got[what][1] in (None, ""):
            said.append(f"no {head}")
            continue
        v, f = got[what]
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            ok = v == mine[what] if what == "units" else abs(v - mine[what]) < 0.01
            (said if ok else wrong).append(f"{head} {v:g}" + ("" if ok else f" on its Summary tab, but its rows add up "
                                                                         f"to {mine[what]:g}"))
            continue
        refs = RANGE.findall(str(f)) if isinstance(f, str) and f.startswith("=") else []
        if cols[what] is None:
            wrong.append(f"{head} on its Summary tab is a formula, but the rows have no "
                         f"{'Total Units' if what == 'units' else 'Total Price'} column for it to sum")
            continue
        want = (data, _letter(cols[what]), 2, last)
        if len(refs) != 1:
            wrong.append(f"{head} on its Summary tab is {f!r}, not one sum over a column of the rows")
            continue
        q, bare, c1, r1, c2, r2 = refs[0]
        have = ((q.replace("''", "'") if q else bare), c1, int(r1), int(r2))
        if c1 != c2 or have != want:
            wrong.append(f"{head} on its Summary tab sums {have[0]}!{c1}{r1}:{c2}{r2}, but the rows are "
                         f"{want[0]}!{want[1]}{want[2]}:{want[1]}{want[3]}: rows were added or removed")
            continue
        said.append(f"{head} sums rows {r1}-{r2}")
    if wrong:
        return None, [f"{label}: {w}" for w in wrong]
    never = "; Excel never calculated them" if any("sums rows" in x for x in said) else ""
    return (f"{label}: {units} units, {(cur + ' ') if cur else ''}{value:,.2f} ({'; '.join(said)}{never})",
            not any(x.startswith("no ") for x in said)), []


# ---- several files ------------------------------------------------------------------------------------------------
def load(paths, brand):
    """(exports | None, checks): every file read, its rows combined by code. None (with a FAIL for each problem) when
    any file cannot be read or fails its Summary gate."""
    files, fails = [], []
    names = collections.Counter(Path(p).name for p in paths)
    for p in paths:
        p = Path(p)
        try:   # MAIN/RTW.xlsx and PRE/RTW.xlsx: a name two files share is told apart by its folder
            files.append(read(p, brand, f"{p.parent.name}/{p.name}" if names[p.name] > 1 else p.name))
        except ExportError as e:
            fails += [dict(Check=name, Result="FAIL", Detail=detail) for name, detail in e.problems]
    if fails:
        return None, fails
    checks = [dict(Check=READ_CHECK, Result="PASS",
                   Detail=f"{len(files)} file(s): " + "; ".join(
                       f"{f['label']} ({f['format']}, {len(f['rows'])} style+colour rows, {f['units']} units)"
                       for f in files)),
              dict(Check=TOTALS_CHECK, Result="PASS" if all(f["summary"][1] for f in files) else "WARN",
                   Detail="; ".join(f["summary"][0] for f in files))]
    return combine(files, brand), checks


def combine(files, brand):
    """{files, rows: {code: the row used}, all: [every row, one per code per file], duplicates, conflicts}."""
    season = (brand or {}).get("season")
    by_code, dups, every = collections.defaultdict(list), [], []
    for f in files:
        first = {}
        for row in f["rows"]:
            if row["code"] in first:
                dups.append(f"{row['code']}: {f['label']} rows {first[row['code']]} and {row['row']}, row "
                            f"{first[row['code']]} used")
                continue
            first[row["code"]] = row["row"]
            by_code[row["code"]].append(row)
            every.append(row)
    rows, conflicts = {}, []
    for code, cands in by_code.items():
        pick = next((c for c in cands if c["season"] and c["season"] == season), cands[0])
        rows[code] = pick
        if len(cands) < 2:
            continue
        differ = [(name, [c[k] for c in cands]) for name, k in FIELDS if len({str(c[k]) for c in cands}) > 1]
        if differ:
            why = "its Season is the order's" if pick["season"] == season and season else \
                f"the first uploaded: no Season is the order's ({season})"
            conflicts.append(f"{code}: " + " and ".join(c["where"] for c in cands) + " disagree on "
                             + "; ".join(f"{name} " + " vs ".join(repr(v) for v in vals) for name, vals in differ)
                             + f". Used {pick['where']}, {why}")
    return dict(files=files, rows=rows, all=every, duplicates=dups, conflicts=conflicts)


# ---- against the OC -------------------------------------------------------------------------------------------------
def one_off(a, b):
    """True when two styles differ by one character: one added, dropped, changed, or two neighbours swapped."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        d = [i for i in range(len(a)) if a[i] != b[i]]
        return len(d) == 1 or (len(d) == 2 and d[1] == d[0] + 1 and a[d[0]] == b[d[1]] and a[d[1]] == b[d[0]])
    short, long_ = sorted((a, b), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def _split(code):
    """(style part, colour part) of a code: the text before and after its last space."""
    head, _, tail = code.rpartition(" ")
    return (head, tail) if head else (code, "")


def near_misses(codes, exports):
    """{OC code: [export rows whose code is one style character off it, with the same colour part]}."""
    out = {}
    for code in codes:
        style, colour = _split(code)
        if len(style) < NEAR_MIN:
            continue
        hits = [r for r in exports["all"] for s, c in [_split(r["code"])]
                if c == colour and len(s) >= NEAR_MIN and one_off(style, s)]
        if hits:
            out[code] = hits
    return out


def joined(lines, exports, brand):
    """(checks, Review rows) for the exports against the OC lines (draft.build's), each keyed by the code the OC prints
    (its join_key code), as the export rows are: join_key_alt may already have moved a line to a live code, and
    match_ignore moves it later. The Review rows have no PO row: each export line no uploaded OC carries, and each OC
    code no export joins."""
    rows, size_map, cur = exports["rows"], (brand or {}).get("size_map"), cost_currency(brand)
    oc, oc_q = {}, collections.Counter()
    for l in lines:   # by the code the OC prints, as the export rows are keyed: join_key_alt may have moved l["code"]
        key = code_for(brand, l["style"], l["fabric"], l["colour"])
        oc.setdefault(key, l)
        for s, q in l["sizes_norm"].items():
            oc_q[(key, size_match(s, size_map))] += q
    hit = [c for c in oc if c in rows]
    missing = [c for c in oc if c not in rows]
    near = near_misses(missing, exports)
    only = [r for r in exports["all"] if r["code"] not in oc]
    files = ", ".join(f["label"] for f in exports["files"])
    out = [dict(Check=MATCH_CHECK, Result="PASS" if hit else "FAIL",
                Detail=f"{len(hit)} of {len(oc)} OC codes are in the order exports ({files})"
                       + ("" if hit else "; wrong exports for this OC, nothing taken from them")),
           dict(Check=OC_ONLY_CHECK, Result="INFO",
                Detail=f"{len(missing)} code(s), drafted without order export data"
                       + (": " + ", ".join(missing) if missing else "")),
           dict(Check=EXPORT_ONLY_CHECK, Result="INFO",
                Detail=f"{len(only)} line(s), never drafted" + (": " + "; ".join(
                    f"{r['code']} on {r['where']}" for r in only) if only else ""))]
    moved = [f"{c}: {rows[c]['where']} prints style {rows[c]['printed_style']}" for c in hit
             if rows[c]["printed_style"] != rows[c]["model"]]
    if moved:
        out.append(dict(Check=TRANSLATED_CHECK, Result="INFO", Detail="; ".join(moved)))
    if near:
        out.append(dict(Check=NEAR_CHECK, Result="WARN", Detail="; ".join(
            f"the OC prints {c}, {r['where']} prints {r['code']}" for c, rs in near.items() for r in rs)
            + ". Not joined: if they are one product, add the OC's style and the export's to the brand config's "
              "export_styles (OC style: export style)"))
    diffs = []
    for c in hit:
        r, l = rows[c], oc[c]
        if r["wholesale"] is not None and iso_currency(r["currency"]) in (None, cur) \
                and abs(r["wholesale"] - l["price"]) > 0.005:
            diffs.append(f"{c} wholesale: {r['where']} {r['wholesale']:g}, OC {cur} {l['price']:g}")
        ex_q = collections.Counter()
        for s, q in r["sizes"].items():
            ex_q[size_match(s, size_map)] += q
        sizes = {s for (code, s) in oc_q if code == c} | set(ex_q)
        bad = [s for s in sort_sizes(sizes) if ex_q[s] != oc_q[(c, s)]]
        if bad:
            diffs.append(f"{c} quantity: " + ", ".join(f"size {s} {r['where']} {ex_q[s]}, OC {oc_q[(c, s)]}"
                                                         for s in bad))
        said = " ".join(str(l.get("colour_name") or "").split())
        if said and said.casefold() != " ".join(r["colour_raw"].split()).casefold():
            diffs.append(f"{c} colour name: {r['where']} {r['colour_raw']!r}, OC {said!r}")
    if diffs:
        out.append(dict(Check=DISAGREE_CHECK, Result="WARN", Detail="; ".join(diffs)))
    if exports["conflicts"]:
        out.append(dict(Check=CONFLICT_CHECK, Result="WARN", Detail="; ".join(exports["conflicts"])))
    if exports["duplicates"]:
        out.append(dict(Check=DUP_CHECK, Result="WARN", Detail="; ".join(exports["duplicates"])))
    review = [_review(r["code"], f"{r['style_name']} in {r['colour']}, {r['qty']} unit(s)",
                      f"on {r['where']}, not on any uploaded OC: not drafted") for r in only]
    for c in missing:
        l = oc[c]
        why = f"no line in the uploaded order exports for {c} ({l['doc']} line {l['line_no']}): nothing taken from them"
        if c in near:
            why += "; " + "; ".join(f"{r['where']} prints {r['code']}, one character off, not joined" for r in near[c])
        review.append(_review(c, None, why))
    return out, review


def _review(code, value, why):
    """A Review row with no PO row and no shade: an order export line, not a drafted cell."""
    return {"Row": None, "Code": code, "Size": None, "Column": REVIEW_COLUMN, "Value": value, "Source": EXPORT,
            "Colour": "", "Why": why}
