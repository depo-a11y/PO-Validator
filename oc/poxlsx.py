"""Reading and writing the house PO buy sheet, plus its Review and Checks sheets."""
import re

import openpyxl
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import PatternFill, Font
from openpyxl.utils import get_column_letter

from .resolve import COLOUR

# Header of Maison Margiela_SS27_PO.xlsx, including its one unheaded column
# (between Variant Compare At Price and Variant Cost). None = unheaded.
PO_HEADER = [
    "Tags Command", "ID", "Handle", "Command", "Title", "Vendor", "Type", "Body HTML", "Status",
    "Published", "Option1 Name", "Option1 Value", "Option2 Name", "Option2 Value", "Variant SKU",
    "Variant Price", "Variant Compare At Price", None, "Variant Cost",
    "Metafield: my_fields.manufacture_code",
    "Metafield: custom.product_season [single_line_text_field]",
    "Metafield: custom.made_in [single_line_text_field]",
    "Metafield: custom.new_sale [single_line_text_field]",
    "Variant Metafield: Variant.cost_price [single_line_text_field]",
    "Wholesale Price", "Total Order", "Order Qty",
    "Variant Metafield: Variant.gtin [single_line_text_field]", "Variant Metafield: HS Code",
    "Metafield: title_tag [string]",
    "Flag",   # FLAG_COL: why a FLAG row is left for a person (oc/draft.py); blank on every NEW and MERGE row
    "OC Line",   # OC_LINE: a FLAG row's OC line ('<document> line <n>'), kept when a person writes the row
]
FLAG_COL = "Flag"
OC_LINE = "OC Line"

AUD_FMT = '_("$"* #,##0.00_);_("$"* \\(#,##0.00\\);_("$"* "-"??_);_(@_)'
EUR_FMT = '_([$€-2]\\ * #,##0.00_);_([$€-2]\\ * \\(#,##0.00\\);_([$€-2]\\ * "-"??_);_(@_)'
AUD_COLS = {"Variant Price", "Variant Compare At Price", "Variant Cost"}
EUR_COLS = {"Wholesale Price", "Total Order"}   # amounts in the brand's cost currency


def money_format(currency):
    """Excel accounting format for an amount in `currency`: EUR keeps the euro-sign format the PO has always had."""
    if currency == "EUR":
        return EUR_FMT
    c = f'"{currency} "'
    return f'_({c}* #,##0.00_);_({c}* \\(#,##0.00\\);_({c}* "-"??_);_(@_)'

FILLS = {"green": PatternFill("solid", fgColor="C6EFCE"),
         "amber": PatternFill("solid", fgColor="FFEB9C"),
         "red": PatternFill("solid", fgColor="FFC7CE"),
         "changed": PatternFill("solid", fgColor="BDD7EE")}

CODE = "Metafield: my_fields.manufacture_code"
MADE_IN = "Metafield: custom.made_in [single_line_text_field]"
SEASON = "Metafield: custom.product_season [single_line_text_field]"
NEW_SALE = "Metafield: custom.new_sale [single_line_text_field]"
COST_PRICE = "Variant Metafield: Variant.cost_price [single_line_text_field]"
TITLE_TAG = "Metafield: title_tag [string]"


# openpyxl saves any string starting '=' as a formula, and Excel treats these leads as one.
FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r")
PO_FORMULA = re.compile(r"=\$?[A-Z]{1,3}\$?\d+")   # the one formula shape a PO carries (scan, value_at)


def clean_text(v):
    """A string minus the control characters openpyxl refuses; anything else unchanged."""
    return ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v


def as_text(cell):
    """Save a string that starts like a formula as text. Not with a leading
    apostrophe: openpyxl keeps it in the value, Excel shows it and Matrixify would
    import it. data_type 's' keeps the visible text exactly as it was."""
    if isinstance(cell.value, str) and cell.value.startswith(FORMULA_LEAD):
        cell.data_type = "s"
    return cell


def append_text(ws, values, keep_formula=None):
    """ws.append for data: every string is written as text, except a value
    keep_formula(value) accepts (a formula the sheet means to carry)."""
    ws.append([clean_text(v) for v in values])
    for c in ws[ws.max_row]:
        if not (keep_formula and isinstance(c.value, str) and keep_formula(c.value)):
            as_text(c)


def write_frame(path, frame, sheet_name="Sheet1", title=None):
    """DataFrame.to_excel(path, index=False, sheet_name=...) without the formula
    hole: pandas hands strings to openpyxl, which saves '=...' as a formula.
    Blank cells ("", NaN, None, NA) are not written at all, as with to_excel.
    `title` goes in the workbook's Title property (File > Info), not in a cell."""
    import pandas as pd
    wb = openpyxl.Workbook()
    if title:
        wb.properties.title = title
    ws = wb.active
    ws.title = sheet_name
    append_text(ws, [str(c) for c in frame.columns])
    for c in ws[1]:
        c.font = Font(bold=True)
    def blank(v):
        return v == "" if isinstance(v, str) else bool(pd.isna(v))

    for row in frame.itertuples(index=False, name=None):
        append_text(ws, [None if blank(v) else v for v in row])
    wb.save(path)


def col_letter(header, name):
    return get_column_letter(header.index(name) + 1)


FORMULA_CHECK = "The PO holds values, not formulas"
PO_SHEET = "Sheet1"   # the draft's PO tab; finalize reads it by name, so a tab dragged in front of it is never read
SHEET_CHECK = f"The PO is on its {PO_SHEET} tab"
PASTE_VALUES = ("The tool reads only values and plain cell copies like =P2, never a sum or a calculation. In "
                "Excel: select the whole sheet, Copy, then Paste Special > Values, save, and upload the PO again.")


class SheetError(ValueError):
    """The workbook has no tab of the name asked for. str() names the tabs it has and the fix."""


class FormulaError(ValueError):
    """A PO cell holds a formula the tool does not read. str() is the whole sheet's list, for a FAIL check. `cell` is
    (row, 0-based column, formula) when value_at refused one cell, else None."""

    def __init__(self, message, cell=None):
        super().__init__(message)
        self.cell = cell


def _ref(value):
    """(column index, row) of a plain '=P2' style same-sheet ref, else None."""
    m = isinstance(value, str) and re.fullmatch(r"=\$?([A-Z]{1,3})\$?(\d+)", value.strip())
    return (openpyxl.utils.column_index_from_string(m.group(1)), int(m.group(2))) if m else None


def _target(value, ws_values, formula=None):
    """The value a plain ref points at, or None when it is not one the tool reads: not a plain ref, outside the
    data rows or columns, or itself a formula (its text would be read as the value)."""
    ref = _ref(value)
    if not ref:
        return None
    col, row = ref
    if row not in ws_values or col > len(ws_values[row]) or (formula and formula[row][col - 1]):
        return None
    return (ws_values[row][col - 1],)


def referrers(raw, formula, row, col):
    """Every formula cell (row, 1-based column) that is a plain ref to (row, col): a formula written into that cell
    would make each of them a ref to a formula, which _target refuses."""
    return [(r, j + 1) for r, vals in raw.items() for j, v in enumerate(vals) if formula[r][j] and _ref(v) == (col, row)]


def value_at(sheet, r, j):
    """The value of data cell (row r, 0-based column j) of a sheet scan() accepted: a formula cell is the value its
    plain ref points at. Every formula is checked against the sheet's formula map, the same test scan() applies,
    so a formula scan() would refuse raises FormulaError here too; none is ever read as its text."""
    raw, formula = sheet
    v = raw[r][j]
    if not formula[r][j]:   # only a formula cell is resolved: text that merely starts with '=' stays text
        return v
    hit = _target(v, raw, formula)
    if not hit:
        raise FormulaError(f"row {r}: unsupported formula {v!r}. {PASTE_VALUES}", cell=(r, j, v))
    return hit[0]


def row_ranges(rows):
    """[2, 3, 4, 6] -> '2-4, 6'."""
    out = []
    for r in sorted(rows):
        if out and r == out[-1][1] + 1:
            out[-1][1] = r
        else:
            out.append([r, r])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


def formula_detail(sheet, header, bad):
    """bad: {column index (0-based): [(row, formula)]} -> one line per column, then what to do."""
    lines = []
    for j in sorted(bad):
        cells = bad[j]
        name = header[j] if header[j] is not None else "no header"
        first = cells[0][1] if isinstance(cells[0][1], str) else "an array formula"
        lines.append(f"sheet {sheet}, column {get_column_letter(j + 1)} ({name}): rows {row_ranges(r for r, _ in cells)} "
                     f"({len(cells)} cell{'' if len(cells) == 1 else 's'}, e.g. {first})")
    return "; ".join(lines) + ". " + PASTE_VALUES


def scan(ws):
    """(header, sheet) of a PO worksheet: header is row 1 without its trailing blanks; sheet is (raw, formula), each
    {row: [per column]} for rows 2 on, the cell values as stored and whether each is a formula. Read its cells with
    value_at.

    A formula other than a plain same-sheet ref to a value in a data row raises FormulaError naming every such column
    and its rows, so a hand PO with calculations is refused as a whole, never read as text or guessed from Excel's
    cache."""
    header = [c.value for c in ws[1]]
    while header and header[-1] is None:
        header.pop()
    raw, formula = {}, {}
    for r in range(2, ws.max_row + 1):
        cells = [ws.cell(r, c) for c in range(1, len(header) + 1)]
        raw[r] = [c.value for c in cells]
        formula[r] = [c.data_type == "f" for c in cells]
    bad = {}
    for r, vals in raw.items():
        for j, (v, f) in enumerate(zip(vals, formula[r])):
            if f and not _target(v, raw, formula):
                bad.setdefault(j, []).append((r, v))
    if bad:
        raise FormulaError(formula_detail(ws.title, header, bad))
    return header, (raw, formula)


def read_po(path, sheet=None):
    """Read a PO buy sheet. Returns (header, rows); each row is a dict keyed by
    header (unheaded columns keyed '_col<N>'), plus '_row' (Excel row number)
    and '_raw' (cell values as stored, formulas unresolved). Raises FormulaError as scan() does. sheet: the tab to read
    by name, raising SheetError when the workbook has none of that name; None reads the first tab."""
    wb = openpyxl.load_workbook(path)
    if sheet is not None and sheet not in wb.sheetnames:
        raise SheetError(f"the workbook has no '{sheet}' tab (its tabs: {', '.join(wb.sheetnames)}). The PO is read "
                         f"from the tab named '{sheet}' only: give the PO tab that name again, and upload it again")
    header, cells = scan(wb[sheet] if sheet is not None else wb.worksheets[0])
    keys = [h if h is not None else f"_col{i + 1}" for i, h in enumerate(header)]
    raw = cells[0]
    rows = []
    for r, vals in raw.items():
        if all(v is None for v in vals):
            continue
        d = {k: value_at(cells, r, j) for j, k in enumerate(keys)}
        d["_row"], d["_raw"] = r, dict(zip(keys, vals))
        rows.append(d)
    return header, rows


def write_po(path, header, rows, review=None, checks=None, fills=None, title=PO_SHEET, raw=False, currency="EUR",
             extra=None, brand=None):
    """rows: list of dicts keyed like read_po. fills: {(row_index, key): colour}. Wholesale Price and Total Order
    are formatted in `currency`, the brand's cost currency. extra: {sheet name: rows} written after Checks. brand:
    the config a draft with descriptions was built with (its Descriptions sheet reads the PO's values through it)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title
    keys = [h if h is not None else f"_col{i + 1}" for i, h in enumerate(header)]
    append_text(ws, header)
    for c in ws[1]:
        c.font = Font(bold=True)
    for i, r in enumerate(rows):
        src = r.get("_raw") if raw else r
        append_text(ws, [(src.get(k) if src else None) for k in keys], PO_FORMULA.fullmatch if raw else None)
        excel_row = i + 2
        for j, h in enumerate(header):
            cell = ws.cell(excel_row, j + 1)
            if h == "Variant Compare At Price" and "Variant Price" in header and \
                    cell.value == f"={col_letter(header, 'Variant Price')}{excel_row}":
                cell.data_type = "f"   # the draft's compare-at copies its own row's price, the one formula kept
            if h in AUD_COLS or (h is None and j > 0 and header[j - 1] in AUD_COLS):
                cell.number_format = AUD_FMT
            elif h in EUR_COLS or str(h).split(" (from ")[0] in EUR_COLS:   # a cart PO's renamed columns too
                cell.number_format = money_format(currency)
    if fills:
        for (i, key), colour in fills.items():
            ws.cell(i + 2, keys.index(key) + 1).fill = FILLS[colour]
    ws.freeze_panes = "A2"
    if review is not None:
        write_table(wb, "Review", review, colour_key="Colour")
    if checks is not None:
        write_table(wb, "Checks", checks, colour_key="Result")
    for name, table in (extra or {}).items():
        write_table(wb, name, table)
    write_descriptions(wb, rows, review, brand)
    wb.save(path)


DESCRIPTIONS = "Descriptions"   # the draft's sheet of NEW product descriptions (oc/describe.py, option B)
DESCRIPTION_COLS = ["Variant SKU", "Manufacture code", "Title (as drafted)", "Description", "Source", "Why",
                    "Type (as drafted)", "Composition (as drafted)", "Made in (as drafted)",
                    "PO composition (as drafted)", "PO made in (as drafted)",
                    "Colourway (as drafted)", "Description (as drafted)"]   # finalize's merge (oc/descimport.py)


def write_descriptions(wb, rows, review, brand):
    """The Descriptions sheet, last: one row per Review row whose Column is the description's, keyed by its product's
    first PO row's Variant SKU, the Description cell shaded as the Review shades it, and the drafted values finalize
    compares with the reviewed PO's (oc/descimport.reconcile). Nothing when there is none."""
    from .describe import DESC_COLUMN
    from .descimport import as_drafted
    desc = [r for r in review or [] if r.get("Column") == DESC_COLUMN]
    if not desc:
        return
    ws = wb.create_sheet(DESCRIPTIONS)
    append_text(ws, DESCRIPTION_COLS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in desc:
        po = rows[r["Row"] - 2]
        append_text(ws, [po.get("Variant SKU"), r["Code"], po.get("Title"), r["Value"], r["Source"], r["Why"]]
                    + as_drafted(r["Value"], po, brand))
        if r["Colour"] in FILLS:
            ws.cell(ws.max_row, DESCRIPTION_COLS.index("Description") + 1).fill = FILLS[r["Colour"]]
    ws.freeze_panes = "A2"
    for col, width in zip("ABCDEFGHIJKLM", (14, 24, 40, 80, 18, 80, 30, 40, 16, 40, 16, 24, 40)):
        ws.column_dimensions[col].width = width


def read_descriptions(path):
    """[{column: value}] from a PO workbook's Descriptions sheet, or None when it has none (a hand-built PO)."""
    wb = openpyxl.load_workbook(path)
    if DESCRIPTIONS not in wb.sheetnames:
        return None
    ws = wb[DESCRIPTIONS]
    head = [c.value for c in ws[1]]
    return [dict(zip(head, (c.value for c in row)), _row=row[0].row) for row in ws.iter_rows(min_row=2)
            if any(c.value is not None for c in row)]


def write_table(wb, name, rows, colour_key=None):
    ws = wb.create_sheet(name)
    if not rows:
        ws.append(["(none)"])
        return ws
    cols = list(rows[0].keys())
    append_text(ws, cols)
    for c in ws[1]:
        c.font = Font(bold=True)
    result_colour = {"PASS": "green", "WARN": "amber", "FAIL": "red", "INFO": None}
    for r in rows:
        append_text(ws, [r.get(c) for c in cols])
        if colour_key and colour_key in cols:
            v = r.get(colour_key)
            colour = v if v in FILLS else result_colour.get(v)
            if colour:
                ws.cell(ws.max_row, cols.index(colour_key) + 1).fill = FILLS[colour]
    ws.freeze_panes = "A2"
    for j, c in enumerate(cols):
        ws.column_dimensions[get_column_letter(j + 1)].width = min(60, max(10, len(str(c)) + 2))
    return ws


def review_row(excel_row, code, size, column, value, source, detail, old=None, include_old=False):
    d = {"Row": excel_row, "Code": code, "Size": size, "Column": column}
    if include_old:
        d["Was"] = old
    d.update({"Value": value, "Source": source, "Colour": COLOUR.get(source, "red"), "Why": detail})
    return d
