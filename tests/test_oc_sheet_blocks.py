"""The spreadsheet reader's print layout (sheet: blocks) and a config's second layout (sheet: also).

A print converted to a spreadsheet lays each order line out as a block of rows: the style row prints the model, fabric,
colour and the line's own size names, the row under it the quantity per size, the line's quantity, unit price and value,
and the rows after it the rest of the model's text. Merged print cells leave a value anywhere from its header's column up
to the next header's. Codes are numbers formatted with leading zeros ("00" shows 9 as 09).

Synthetic data only: every code, name and amount here is invented, and every file is built in the test."""
import copy
import re

import openpyxl
import pytest

import test_oc_tool as base
from oc import brand as brandm, service
from oc.adapters import sheet

TOP = [{"A1": "Collection: SYNTH 2099\nOrder Proposal: 1.234\nCurrency: EURO",
        "F1": "Line: SYNTH UOMO\nDelivery: SOON", "U1": "Page 1 /  2"},
       {"A2": "Invoice To: 1\nA SHOP", "E2": "Delivey Client:"}]
HEADER = {"A5": "Model", "G5": "Fabric", "H5": "Colour", "I5": "Quantity/Ransoms", "X5": "Qty", "Y5": "Price ex works",
          "AB5": "Total"}
SIZES = ["44", "46", "48", "50"]


def block(r, code, words, fabric, colour, qtys, price, more=None, sizes=SIZES, col="C"):
    """The cells of one line's block starting at row r: style row, quantity row, then `more` text rows."""
    cells = {f"{col}{r}": f"{code}\n{words}", f"G{r}": fabric, f"H{r}": colour if isinstance(colour, tuple) else (colour, "00")}
    letters = "IJKLMNOP"
    for k, s in enumerate(sizes):
        cells[f"{letters[k]}{r}"] = float(s) if re.fullmatch(r"\d+", s) else s
    total = sum(q or 0 for q in qtys)
    for k, q in enumerate(qtys):
        if q:
            cells[f"{letters[k]}{r + 1}"] = float(q)
    cells.update({f"X{r + 1}": total, f"Y{r + 1}": float(price), f"AB{r + 1}": total * price})
    for k, t in enumerate(more or []):
        cells[f"{col}{r + 2 + k}"] = t
    return cells


def lines_cells():
    c = {}
    c.update(block(6, "ZX01A0001", "GIACCA - ALPHA", "WZZ", 9, [1, 2, 0, 0], 100, ["JKT - BLACK"]))
    c.update(block(9, "ZX01A0002", "GONNA - BETA", "WZZ", 138, [0, 0, 0, 0], 50, ["SKIRT - SLATE"]))   # not ordered
    c.update(block(12, "ZY01A0003", "SCARPE - GAMMA - BLACK", (1, "0000"), 9, [0, 0, 3, 1], 70))
    c.update({"B15": "* MIN 3 PCS PER STYLE", "S16": "Total Order\n0,00", "V16": "Total Items\n0", "W16": 7.0,
              "AB16": 650.0, "A17": "NOTE\nmen", "AA17": 0})
    return c


def write_print(path, cells):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Table 1"
    for ref, v in cells.items():
        v, fmt = v if isinstance(v, tuple) else (v, None)
        ws[ref] = v
        if fmt:
            ws[ref].number_format = fmt
    wb.save(path)
    return str(path)


def write_pages(path, pages):
    """One worksheet per page, as a converter that splits the print into tables does."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for n, cells in enumerate(pages, 1):
        ws = wb.create_sheet(f"Table {n}")
        for ref, v in cells.items():
            v, fmt = v if isinstance(v, tuple) else (v, None)
            ws[ref] = v
            if fmt:
                ws[ref].number_format = fmt
    wb.save(path)
    return str(path)


def print_cells(extra=None):
    c = {}
    for t in TOP:
        c.update(t)
    c.update(HEADER)
    c.update(lines_cells())
    c.update(extra or {})
    return c


PRINT = dict(
    blocks=True,
    columns=dict(style={"header": "Model", "split": " ", "part": 1},
                 description={"header": "Model", "from": 11}, product_class={"header": "Model", "from": 11},
                 fabric="Fabric", colour_code="Colour", size="Quantity/Ransoms", qty="Qty", price="Price ex works",
                 line_value="Total"),
    fields=dict(doc={"label": "Order Proposal:"}, gender={"label": "Line:"}),
    currency="EUR", totals="none",
    select=dict(column={"header": "Model", "to": 2}, values=["ZX", "ZY"], known=["ZX", "ZY", "ZW"]),
)


def cfg(**over):
    s = copy.deepcopy(PRINT)
    for k, v in over.items():
        if v is None:
            s.pop(k, None)
        else:
            s[k] = v
    data = {k: v for k, v in base.BRAND.items() if k != "oc_label"}
    data.update(vendor="TEST BRAND", adapter="sheet", join_key="{style} {fabric} {colour}", sheet=s)
    return brandm.with_season(brandm.from_mapping(data, "test config", "test"), data["season"])


def parse(path, config):
    return sheet.parse(path, config)


def lines(docs):
    return [l for d in docs for l in d["lines"]]


# ---- blocks ----------------------------------------------------------------------------------------------------------
def test_a_print_reads_one_line_per_block_with_its_own_sizes_and_printed_codes(tmp_path):
    docs, problems = parse(write_print(tmp_path / "p.xlsx", print_cells()), cfg())
    assert problems == []
    (d,) = docs
    assert (d["doc"], d["gender"], d["currency"]) == ("1.234", "MEN", "EUR")
    got = [(l["style"], l["fabric"], l["colour"], l["sizes"], l["qty"], l["price"], l["line_value"], l["description"])
           for l in d["lines"]]
    assert got == [
        ("ZX01A0001", "WZZ", "09", {"44": 1, "46": 2}, 3, 100.0, 300.0, "GIACCA - ALPHA JKT - BLACK"),
        ("ZY01A0003", "0001", "09", {"48": 3, "50": 1}, 4, 70.0, 280.0, "SCARPE - GAMMA - BLACK"),
    ]
    assert d["total_qty"] == 7 and d["net"] == 580.0


def test_a_block_whose_sizes_do_not_add_up_to_its_printed_qty_fails_naming_the_print_row(tmp_path):
    got = parse(write_print(tmp_path / "p.xlsx", print_cells({"X7": 4})), cfg())[1]
    assert any("Table 1 row 6" in p and "ZX01A0001" in p and "sizes sum 3" in p and "Qty prints 4" in p for p in got), got


def test_a_quantity_row_with_no_style_row_above_fails(tmp_path):
    got = parse(write_print(tmp_path / "p.xlsx", print_cells({"K20": 2.0, "X20": 2, "Y20": 10.0})), cfg())[1]
    assert any("Table 1 row 20" in p and "no style row" in p for p in got), got


def test_a_quantity_under_a_size_column_the_style_row_does_not_name_fails(tmp_path):
    got = parse(write_print(tmp_path / "p.xlsx", print_cells({"M7": 1.0, "X7": 4})), cfg())[1]
    assert any("Table 1 row 7" in p and "no size" in p for p in got), got


def test_a_value_sits_anywhere_under_its_merged_header(tmp_path):
    cells = print_cells()
    for r in (6, 7, 8):
        if f"C{r}" in cells:
            cells[f"D{r}"] = cells.pop(f"C{r}")
    (l, _) = lines(parse(write_print(tmp_path / "p.xlsx", cells), cfg())[0])
    assert (l["style"], l["description"]) == ("ZX01A0001", "GIACCA - ALPHA JKT - BLACK")


def test_select_reads_the_line_code_from_part_of_a_column(tmp_path):
    docs, problems = parse(write_print(tmp_path / "p.xlsx", print_cells()), cfg(select=dict(
        column={"header": "Model", "to": 2}, values=["ZY"], known=["ZX", "ZY"])))
    assert problems == [] and [l["style"] for l in lines(docs)] == ["ZY01A0003"]
    assert any("ZX" in n and "left out" in n for n in docs[0]["notes"]), docs[0]["notes"]


def test_a_line_code_no_config_knows_fails(tmp_path):
    cells = print_cells()
    cells["C6"] = "QQ01A0001\nGIACCA - ALPHA"
    got = parse(write_print(tmp_path / "p.xlsx", cells), cfg())[1]
    assert any("'QQ' is in no brand config's select" in p for p in got), got


def test_a_print_split_into_one_worksheet_per_page_is_read_whole(tmp_path):
    cells = print_cells()
    second = dict(HEADER)
    second = {re.sub(r"\d+$", "1", k): v for k, v in second.items()}
    second.update({k: v for k, v in block(2, "ZX01A0009", "GIACCA - DELTA - BLACK", "WZZ", 9, [0, 1, 1, 0], 100).items()})
    docs, problems = parse(write_pages(tmp_path / "p.xlsx", [cells, second]), cfg())
    assert problems == [], problems
    assert [l["style"] for l in lines(docs)] == ["ZX01A0001", "ZY01A0003", "ZX01A0009"]


def test_a_repeated_header_row_starts_no_line(tmp_path):
    cells = print_cells({k.replace("5", "18"): v for k, v in HEADER.items()})
    cells.update(block(19, "ZX01A0009", "GIACCA - DELTA - BLACK", "WZZ", 9, [0, 1, 1, 0], 100))
    docs, problems = parse(write_print(tmp_path / "p.xlsx", cells), cfg())
    assert problems == [], problems
    assert [l["style"] for l in lines(docs)] == ["ZX01A0001", "ZY01A0003", "ZX01A0009"]


def test_without_blocks_the_same_print_reads_no_line(tmp_path):
    got = parse(write_print(tmp_path / "p.xlsx", print_cells()), cfg(blocks=None))[1]
    assert got, "a print read row by row must not pass"


@pytest.mark.parametrize("over, msg", [
    (dict(size_columns=["44"]), "sheet: blocks .*size_columns"),
    (dict(sections=True), "sheet: blocks .*sections"),
    (dict(line_value_per="row"), "sheet: blocks .*line_value_per"),
    (dict(totals=dict(label="Total", qty="Qty", value="Total")), "sheet: blocks .*totals"),
    (dict(blocks="yes"), "sheet: blocks is true or false"),
])
def test_blocks_refuse_keys_it_does_not_read(over, msg):
    with pytest.raises(brandm.BrandError, match=msg):
        cfg(**over)


# ---- also: a second layout --------------------------------------------------------------------------------------------
FLAT_HEAD = ["line", "style", "fabric", "colour", "size", "units", "price"]
FLAT_ROWS = [["ZX", "ZX01A0001", "WZZ", "09", "44", 2, 100.0], ["ZW", "ZW01A0007", "WZZ", "09", "46", 1, 10.0]]
FLAT = dict(columns=dict(style="style", fabric="fabric", colour_code="colour", size="size", qty="units", price="price"),
            currency="EUR", totals="none", select=dict(column="line", values=["ZX", "ZY"], known=["ZX", "ZY", "ZW"]))


def two_cfg(**flat_over):
    flat = dict(copy.deepcopy(FLAT), **flat_over)
    flat["also"] = copy.deepcopy(PRINT)
    data = {k: v for k, v in base.BRAND.items() if k != "oc_label"}
    data.update(vendor="TEST BRAND", adapter="sheet", join_key="{style} {fabric} {colour}", sheet=flat)
    return brandm.with_season(brandm.from_mapping(data, "test config", "test"), data["season"])


def write_flat(path, rows):
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    wb.save(path)
    return str(path)


def test_a_config_reads_its_first_layout_and_then_its_second(tmp_path):
    docs, problems = parse(write_flat(tmp_path / "f.xlsx", [FLAT_HEAD] + FLAT_ROWS), two_cfg())
    assert problems == [] and [(l["style"], l["sizes"]) for l in lines(docs)] == [("ZX01A0001", {"44": 2})]
    docs, problems = parse(write_print(tmp_path / "p.xlsx", print_cells()), two_cfg())
    assert problems == [] and [l["style"] for l in lines(docs)] == ["ZX01A0001", "ZY01A0003"]


def test_a_file_in_neither_layout_names_what_each_missed(tmp_path):
    got = parse(write_flat(tmp_path / "f.xlsx", [["Something", "Else"], [1, 2]]), two_cfg())[1]
    assert len(got) == 1 and "layout 1" in got[0] and "layout 2 (also)" in got[0], got
    assert "'style'" in got[0] and "'Quantity/Ransoms'" in got[0], got


def test_the_second_layout_is_checked_when_the_config_loads():
    bad = copy.deepcopy(PRINT)
    bad["columns"].pop("price")
    data = {k: v for k, v in base.BRAND.items() if k != "oc_label"}
    data.update(vendor="TEST BRAND", adapter="sheet", join_key="{style} {fabric} {colour}",
                sheet=dict(copy.deepcopy(FLAT), also=bad))
    with pytest.raises(brandm.BrandError, match=r"also: .*needs price"):
        brandm.from_mapping(data, "test config", "test")
    nested = dict(copy.deepcopy(PRINT), also=copy.deepcopy(FLAT))
    data["sheet"] = dict(copy.deepcopy(FLAT), also=nested)
    with pytest.raises(brandm.BrandError, match="also: .*one level"):
        brandm.from_mapping(data, "test config", "test")


def test_a_draft_from_the_second_layout_goes_through_the_service(tmp_path):
    docs, checks, _ = service.read_oc(write_print(tmp_path / "p.xlsx", print_cells()), two_cfg())
    assert [l["style"] for l in lines(docs)] == ["ZX01A0001", "ZY01A0003"]
    assert not [c for c in checks if c["Result"] == "FAIL"], [c for c in checks if c["Result"] == "FAIL"]


def test_a_one_size_line_that_prints_only_its_quantity_orders_it_in_that_size(tmp_path):
    cells = print_cells(block(20, "ZX01A0005", "BERRETTO - HAT - BLACK", "M", 9, [0], 20, sizes=["UNI"]))
    cells.update({"X21": 3.0, "AB21": 60.0})
    docs, problems = parse(write_print(tmp_path / "p.xlsx", cells), cfg(size_map={"UNI": "OS"}))
    assert problems == [], problems
    assert [(l["style"], l["sizes"]) for l in lines(docs)][-1] == ("ZX01A0005", {"OS": 3})


def test_a_totals_row_of_numbers_alone_is_checked_against_every_block(tmp_path):
    good = print_cells({"X18": 7, "AB18": 580.0})
    assert parse(write_print(tmp_path / "g.xlsx", good), cfg())[1] == []
    assert parse(write_print(tmp_path / "s.xlsx", good), cfg(select=dict(
        column={"header": "Model", "to": 2}, values=["ZY"], known=["ZX", "ZY"])))[1] == []   # select reads after
    got = parse(write_print(tmp_path / "b.xlsx", print_cells({"X18": 8, "AB18": 580.0})), cfg())[1]
    assert any("row 18" in p and "(8 units, 580.00) are not its blocks' (7 units, 580.00)" in p for p in got), got


def test_a_text_row_with_numbers_in_the_size_columns_is_not_a_style_row(tmp_path):
    cells = print_cells({"A15": "NOTE\nwomen", "N15": 0, "AA15": 0, "C16": "* MIN 3 PCS"})
    docs, problems = parse(write_print(tmp_path / "p.xlsx", cells), cfg())
    assert problems == [] and len(lines(docs)) == 2, problems


def test_a_print_with_no_quantity_on_any_line_says_nothing_is_ordered(tmp_path):
    cells = print_cells(block(20, "ZX01A0009", "GONNA - ZERO", "WZZ", 9, [0, 0, 0, 0], 10))
    for ref in [k for k in cells if re.fullmatch(r"[I-P](7|13)", k)]:
        cells.pop(ref)
    cells.update({"X7": 0, "AB7": 0, "X13": 0, "AB13": 0})
    path = write_print(tmp_path / "p.xlsx", cells)
    docs, got = parse(path, cfg())
    assert docs == [] and len(got) == 1 and "4 lines, none with a quantity: nothing is ordered" in got[0], got
    _, checks, _ = service.read_oc(path, cfg())
    (fail,) = [c for c in checks if c["Result"] == "FAIL"]
    assert "nothing is ordered" in fail["Detail"] and "update the mapping" not in fail["Detail"], fail


def test_part_counts_from_the_end_when_negative(tmp_path):
    cells = print_cells()
    docs, problems = parse(write_print(tmp_path / "p.xlsx", cells), cfg(columns=dict(
        PRINT["columns"], fabric={"header": "Model", "split": " ", "part": -1})))
    assert problems == [] and [l["fabric"] for l in lines(docs)] == ["BLACK", "BLACK"], problems
    with pytest.raises(brandm.BrandError, match="columns: fabric is a header text"):
        cfg(columns=dict(PRINT["columns"], fabric={"header": "Model", "split": " ", "part": 0}))


def test_a_quantity_printed_as_text_still_makes_a_quantity_row(tmp_path):
    cells = print_cells({"X7": "3", "AB7": "300", "X13": "4", "AB13": "280"})
    docs, problems = parse(write_print(tmp_path / "p.xlsx", cells), cfg())
    assert problems == [] and [l["qty"] for l in lines(docs)] == [3, 4], problems


@pytest.mark.parametrize("drop", ["size", "qty"])
def test_blocks_needs_the_size_and_quantity_columns(drop):
    with pytest.raises(brandm.BrandError, match=f"sheet: blocks needs columns: {drop}"):
        cfg(columns={k: v for k, v in PRINT["columns"].items() if k != drop})


def test_a_doc_the_print_dropped_is_named_after_the_file_when_optional(tmp_path):
    cells = print_cells({"A1": "Collection: SYNTH 2099\nCurrency: EURO"})
    path = write_print(tmp_path / "proposal.xlsx", cells)
    assert any("no doc right of 'Order Proposal:'" in p for p in parse(path, cfg())[1])
    docs, problems = parse(path, cfg(fields=dict(PRINT["fields"], doc={"label": "Order Proposal:", "optional": True})))
    assert problems == [] and [d["doc"] for d in docs] == ["proposal"], problems
    assert any("no doc printed" in n for n in docs[0]["notes"]), docs[0]["notes"]


def test_only_doc_may_be_optional():
    with pytest.raises(brandm.BrandError, match="fields: gender is"):
        cfg(fields=dict(PRINT["fields"], gender={"label": "Line:", "optional": True}))
    with pytest.raises(brandm.BrandError, match="fields: doc is"):
        cfg(fields=dict(PRINT["fields"], doc={"label": "Order Proposal:", "optional": "yes"}))
