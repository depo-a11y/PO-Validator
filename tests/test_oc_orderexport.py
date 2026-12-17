"""MAIN and PRE order exports (oc/orderexport.py) through service.draft, on synthetic NuORDER-shaped files, a synthetic
catalog and synthetic OC lines in the shape the readers return. Every code, name, price and season here is invented
(seasons 98 and 99)."""
import csv
import io
import types

import openpyxl
import pytest
import yaml

import test_oc_tool as base
from oc import brand as brandm, catalog as catm, orderexport as oe, poxlsx, service
from oc.resolve import EXPORT

SEASON = "S/S 99"
BRAND = dict({k: v for k, v in base.BRAND.items() if k != "oc_label"}, vendor="TEST ATELIER", season=SEASON,
             join_key="{style} {colour}", product_class_types={},
             subcategory_types={"BALLERINAS": "SHOES BALLERINAS", "PANTALON / TROUSER": "CLOTHING PANTS TROUSERS",
                                "SHOULDER BAG": "BAGS SHOULDER BAGS", "MULE": "SHOES SANDALS"},
             colour_families={"BLACK": ["black", "noir"], "BEIGE": ["beige"], "WHITE": ["white", "blanc"]},
             _name="atelier", _path="test config")

FLATS, BAG, NEAR, PANTS, PRE_ONLY, LIVE = ("ZQ3A9901AB12 999", "ZQ1S9902CD34 A45", "ZQ7K415X0P98 999",
                                           "ZQ9P9903EF56 000", "ZQ1S9904GH78 999", "ZQ8L9905JK90 999")
NEAR_EXPORT = "ZQ7K4015X0P98 999"

HEAD = ["Season", "Color", "Color Code", "Style Number", "Image", "Name", "Wholesale (EUR)", "M.S.R.P. (EUR)",
        "Division", "Department", "Category", "Subcategory", "Product Notes", "Ship Start", "Ship End",
        "Total Price (EUR)", "Total Units"]


def ex_row(season, code, colour, name, wholesale, msrp, division, category, subcategory, sizes):
    """One export row: sizes is [(size, qty or '')], each priced at the wholesale."""
    style, cc = code.split(" ")
    return dict(season=season, colour=colour, cc=f"{cc} - {colour}", style=style, name=name, wholesale=wholesale,
                msrp=msrp, division=division, category=category, subcategory=subcategory, sizes=sizes)


def write_export(path, rows, summary="formula", head=HEAD, sheet="NuORDER Order Data", shift=0):
    """A NuORDER Order Data workbook: per-row Total Price / Total Units and the Summary as formulas Excel never
    calculated (as NuORDER writes them), or summary="values" with the given (units, total) saved, or None."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    n = max(len(r["sizes"]) for r in rows) if rows else 1
    ws.append(head + [h for k in range(1, n + 1) for h in (f"Size {k}", f"Qty {k}", f"Size price {k}")])
    for i, r in enumerate(rows, 2):
        cells = []
        for s, q in r["sizes"]:
            cells += [s, q, r["wholesale"]]
        qtys = [openpyxl.utils.get_column_letter(len(head) + 2 + 3 * k) for k in range(len(r["sizes"]))]
        ws.append([r["season"], r["colour"], r["cc"], r["style"], None, r["name"], r["wholesale"], r["msrp"],
                   r["division"], r["division"], r["category"], r["subcategory"], "", None, None,
                   "=SUM(" + ",".join(f"{q}{i}" for q in qtys) + f")*{r['wholesale']}",
                   "=SUM(" + ",".join(f"{q}{i}" for q in qtys) + ")"] + cells)
    if summary is not None:
        s = wb.create_sheet("Summary")
        s.append(["THIS TAB IS INFORMATIONAL ONLY"])
        s.append(["Changes made here will NOT be imported"])
        s.append([])
        s.append(["Order Type", ""])
        last = len(rows) + 1 + shift
        if summary == "formula":
            s.append(["Total Units", f"=SUM(SUM('{sheet}'!Q2:Q{last}))"])
            s.append(["Order Total", f"=SUM(SUM('{sheet}'!P2:P{last}))"])
        else:
            s.append(["Total Units", summary[0]])
            s.append(["Order Total", summary[1]])
    wb.save(path)
    return str(path)


def _line(no, code, sizes, price, colour_name=None):
    style, colour = code.split(" ")
    qty = sum(sizes.values())
    return dict(line_no=no, style=style, fabric="", colour=colour, product_class="", sizes=sizes, qty=qty,
                price=price, line_value=qty * price, colour_name=colour_name)


def _docs(lines):
    return [dict(doc="RC-99-1", collection="", gender=None, lines=lines, total_qty=sum(l["qty"] for l in lines),
                 net=sum(l["line_value"] for l in lines), currency="EUR", label=None)]


OC_LINES = [_line(1, FLATS, {"36": 1, "37": 2}, 321.0), _line(2, BAG, {"TU": 2}, 678.0, colour_name="BEIGE"),
            _line(3, NEAR, {"37": 1}, 345.0), _line(4, PANTS, {"38": 1}, 456.0), _line(5, LIVE, {"TU": 1}, 987.0)]


@pytest.fixture
def oc_stub(monkeypatch):
    """The OC reader replaced by synthetic lines (no real OC is ever committed)."""
    state = {"docs": _docs([dict(l) for l in OC_LINES])}
    monkeypatch.setattr(service, "adapter",
                        lambda cfg: types.SimpleNamespace(parse_checked=lambda path: state["docs"]))
    return state


def catalog(tmp_path):
    rows = [base._variant("7", "Le Test Bag in Black", "WOMEN BAGS SHOULDER BAGS", "Active", LIVE, "BLACK", "OS",
                          "ZXFW98001", "2687.00", "2687.00", "1573.00", True)]
    rows[0].update({"Vendor": "TEST ATELIER", catm.SEASON: "F/W 98", "Tags": "WOMEN, F/W 98"})
    p = tmp_path / "catalog.csv"
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=base.CAT_COLS)
        w.writeheader()
        w.writerows(rows)
    return str(p)


SHOE_SIZES = [("35", ""), ("36", 1), ("37", 2), ("38", "")]


def exports(tmp_path, pre_first=False):
    d = tmp_path / "exports"
    d.mkdir(exist_ok=True)
    main_shoes = write_export(d / "MAIN-SHOES.xlsx", [
        ex_row("99S", FLATS, "NOIR", "Atelier Flats", 321, 789, "SHOES WOMAN", "BALLERINAS", "BALLERINAS", SHOE_SIZES),
        ex_row("99S", NEAR_EXPORT, "NOIR", "Slingbacks 99", 345, 876, "SHOES WOMAN", "SLINGBACKS", "HEEL SLINGBACKS",
               [("37", 1)])])
    main_bags = write_export(d / "MAIN-BAGS.xlsx", [
        ex_row("99S", BAG, "BEIGE CLAIR", "Petit", 567, 1357, "LEATHER GOODS WOMAN", "LARGE LEATHER GOOD",
               "SHOULDER BAG", [("TU", 3)]),
        ex_row("99S", LIVE, "NOIR", "Moyen", 987, 2345, "LEATHER GOODS WOMAN", "LARGE LEATHER GOOD", "SHOULDER BAG",
               [("TU", 1)])])
    main_rtw = write_export(d / "MAIN-RTW.xlsx", [
        ex_row("99S", PANTS, "BLANC", "Seamed Pants", 456, 1234, "PRET A PORTER", "DENIM", "PANTALON / TROUSER",
               [("36", ""), ("38", 1), ("40", "")])])
    pre_rtw = write_export(d / "PRE-RTW.xlsx", [
        ex_row("99W", PANTS, "BLANC", "Seam Pants", 456, 1234, "PRET A PORTER", "DENIM", "PANTALON / TROUSER",
               [("36", 2), ("38", 2)])])
    pre_bags = write_export(d / "PRE-BAGS.xlsx", [
        ex_row("99W", PRE_ONLY, "NOIR", "Long Bag", 654, 2109, "LEATHER GOODS WOMAN", "LARGE LEATHER GOOD",
               "CROSS BODY", [("TU", 2)])])
    main = [main_shoes, main_bags, main_rtw]
    pre = [pre_rtw, pre_bags]
    return pre + main if pre_first else main + pre


def draft(tmp_path, brand=None, paths=None, **kw):
    po, review, checks = service.draft("oc.pdf", catalog(tmp_path), dict(brand or BRAND), **kw,
                                       order_exports=exports(tmp_path) if paths is None else paths)
    return po, review, checks


def check(checks, name):
    (c,) = [c for c in checks if c["Check"] == name]
    return c


def cells(review, code, column):
    return review[(review["Code"] == code) & (review["Column"] == column)]


# ---- the draft --------------------------------------------------------------------------------------------------
def test_a_new_line_takes_name_gender_type_colour_and_run_from_its_export_amber_with_file_and_row(tmp_path, oc_stub):
    po, review, checks = draft(tmp_path)
    assert po is not None and not service.blocking(checks)
    where = "MAIN-SHOES.xlsx row 2 (99S): "
    want = {"Title": "Atelier Flats in Noir", "Type": "WOMEN SHOES BALLERINAS", "Option1 Value": "BLACK"}
    for column, value in want.items():
        x = cells(review, FLATS, column)
        assert set(x["Value"]) == {value}, (column, x)
        assert set(x["Source"]) == {EXPORT} and set(x["Colour"]) == {"amber"}, (column, x)
        assert all(w.startswith(where) for w in x["Why"]), (column, list(x["Why"]))
    assert "Division" not in " ".join(cells(review, FLATS, "Type")["Why"])
    sizes = cells(review, FLATS, "Option2 Value")
    assert list(sizes["Value"]) == ["35", "36", "37", "38"]   # the export's run: 35 and 38 not ordered
    assert set(sizes[sizes["Value"].isin(["35", "38"])]["Source"]) == {EXPORT}
    ws = openpyxl.load_workbook(io.BytesIO(po))["Sheet1"]
    head = [c.value for c in ws[1]]
    rows = [r for r in range(2, ws.max_row + 1) if ws.cell(r, head.index(poxlsx.CODE) + 1).value == FLATS]
    for column in want:
        assert {ws.cell(r, head.index(column) + 1).fill.fgColor.rgb for r in rows} == {"00FFEB9C"}, column


def test_the_export_gender_names_the_type_over_the_brands_default(tmp_path, oc_stub):
    assert BRAND["default_gender"] == "MEN"
    _, review, _ = draft(tmp_path)
    assert set(cells(review, FLATS, "Type")["Value"]) == {"WOMEN SHOES BALLERINAS"}
    assert set(cells(review, PANTS, "Type")["Value"]) == {"MEN CLOTHING PANTS TROUSERS"}   # PRET A PORTER names none


def test_a_euro_msrp_is_named_in_the_review_and_the_price_stays_blank(tmp_path, oc_stub):
    po, review, checks = draft(tmp_path)
    x = cells(review, FLATS, "Variant Price")
    assert set(x["Value"].map(lambda v: v is None or v != v)) == {True}
    why = " ".join(x["Why"])
    assert "EUR 789" in why and "MAIN-SHOES.xlsx row 2 (99S): M.S.R.P. (EUR)" in why and "not an AUD price" in why
    assert check(checks, "Every NEW row has a retail price")["Result"] == "FAIL"   # fixed in the sheet


def test_an_aud_msrp_is_the_brands_rrp(tmp_path, oc_stub):
    d = tmp_path / "aud"
    d.mkdir()
    path = write_export(d / "MAIN-SHOES.xlsx", [
        ex_row("99S", FLATS, "NOIR", "Atelier Flats", 321, 1987, "SHOES WOMAN", "BALLERINAS", "BALLERINAS",
               SHOE_SIZES)], head=[h.replace("M.S.R.P. (EUR)", "M.S.R.P. (AUD)") for h in HEAD])
    oc_stub["docs"] = _docs([dict(OC_LINES[0])])
    _, review, _ = draft(tmp_path, paths=[path])
    x = cells(review, FLATS, "Variant Price")
    assert set(x["Value"]) == {1987} and set(x["Source"]) == {EXPORT}
    assert all("brand RRP A$1987 (MAIN-SHOES.xlsx row 2 (99S): M.S.R.P. (AUD))" in w for w in x["Why"])


def test_the_oc_wins_where_an_export_disagrees_and_a_warn_lists_each_case(tmp_path, oc_stub):
    po, review, checks = draft(tmp_path)
    detail = check(checks, oe.DISAGREE_CHECK)
    assert detail["Result"] == "WARN"
    assert f"{BAG} wholesale: MAIN-BAGS.xlsx row 2 (99S) 567, OC EUR 678" in detail["Detail"]
    assert f"{BAG} quantity: size OS MAIN-BAGS.xlsx row 2 (99S) 3, OC 2" in detail["Detail"]
    assert f"{BAG} colour name: MAIN-BAGS.xlsx row 2 (99S) 'BEIGE CLAIR', OC 'BEIGE'" in detail["Detail"]
    assert FLATS not in detail["Detail"] and LIVE not in detail["Detail"]
    ws = openpyxl.load_workbook(io.BytesIO(po))["Sheet1"]
    head = [c.value for c in ws[1]]
    bag = [{h: ws.cell(r, j + 1).value for j, h in enumerate(head)} for r in range(2, ws.max_row + 1)
           if ws.cell(r, head.index(poxlsx.CODE) + 1).value == BAG]
    assert [(r["Order Qty"], r["Wholesale Price"]) for r in bag] == [(2, 678)]


def test_the_qty_checks_still_pass_with_the_exports(tmp_path, oc_stub):
    _, _, checks = draft(tmp_path)
    assert check(checks, "Qty per code+size equals the OC")["Result"] == "PASS"
    assert check(checks, "PO Order Qty and Total Order equal the OC")["Result"] == "PASS"
    assert check(checks, oe.MATCH_CHECK)["Detail"].startswith("4 of 5 OC codes are in the order exports")


def test_main_and_pre_disagreeing_is_a_warn_and_the_orders_season_wins_whichever_came_first(tmp_path, oc_stub):
    for pre_first in (False, True):
        po, review, checks = service.draft("oc.pdf", catalog(tmp_path), dict(BRAND),
                                           order_exports=exports(tmp_path, pre_first=pre_first))
        c = check(checks, oe.CONFLICT_CHECK)
        assert c["Result"] == "WARN" and PANTS in c["Detail"]
        assert "Name 'Seamed Pants' vs 'Seam Pants'" in c["Detail"] or \
            "Name 'Seam Pants' vs 'Seamed Pants'" in c["Detail"]
        assert "Used MAIN-RTW.xlsx row 2 (99S), its Season is the order's" in c["Detail"]
        assert set(cells(review, PANTS, "Title")["Value"]) == {"Seamed Pants in Blanc"}


def test_with_no_export_in_the_orders_season_the_first_uploaded_is_used_and_said(tmp_path, oc_stub):
    _, _, checks = draft(tmp_path, brand=dict(BRAND, season="F/W 99"))
    assert "Used MAIN-RTW.xlsx row 2 (99S), the first uploaded" not in check(checks, oe.CONFLICT_CHECK)["Detail"]
    assert "Used PRE-RTW.xlsx row 2 (99W), its Season is the order's" in check(checks, oe.CONFLICT_CHECK)["Detail"]
    _, _, checks = draft(tmp_path, brand=dict(BRAND, season="F/W 98"))
    assert "Used MAIN-RTW.xlsx row 2 (99S), the first uploaded: no Season is the order's (F/W 98)" in \
        check(checks, oe.CONFLICT_CHECK)["Detail"]


def test_a_pre_line_on_no_oc_is_listed_and_never_drafted(tmp_path, oc_stub):
    po, review, checks = draft(tmp_path)
    c = check(checks, oe.EXPORT_ONLY_CHECK)
    assert c["Result"] == "INFO"
    assert f"{PRE_ONLY} on PRE-BAGS.xlsx row 2 (99W)" in c["Detail"] and f"{NEAR_EXPORT} on MAIN-SHOES.xlsx" in c["Detail"]
    x = cells(review, PRE_ONLY, oe.REVIEW_COLUMN)
    assert list(x["Why"]) == ["on PRE-BAGS.xlsx row 2 (99W), not on any uploaded OC: not drafted"]
    assert list(x["Row"].isna()) == [True]
    ws = openpyxl.load_workbook(io.BytesIO(po))["Sheet1"]
    codes = {ws.cell(r, [c.value for c in ws[1]].index(poxlsx.CODE) + 1).value for r in range(2, ws.max_row + 1)}
    assert PRE_ONLY not in codes and NEAR_EXPORT not in codes and {FLATS, BAG, NEAR, PANTS, LIVE} <= codes


def test_a_style_one_character_off_is_a_warn_naming_both_and_is_not_joined(tmp_path, oc_stub):
    _, review, checks = draft(tmp_path)
    c = check(checks, oe.NEAR_CHECK)
    assert c["Result"] == "WARN"
    assert f"the OC prints {NEAR}, MAIN-SHOES.xlsx row 3 (99S) prints {NEAR_EXPORT}" in c["Detail"]
    assert NEAR in check(checks, oe.OC_ONLY_CHECK)["Detail"]
    assert EXPORT not in set(review[review["Code"] == NEAR].query("Column != @oe.REVIEW_COLUMN")["Source"])
    (why,) = cells(review, NEAR, oe.REVIEW_COLUMN)["Why"]
    assert why.startswith(f"no line in the uploaded order exports for {NEAR} (RC-99-1 line 3)")
    assert f"MAIN-SHOES.xlsx row 3 (99S) prints {NEAR_EXPORT}, one character off, not joined" in why
    assert check(checks, "Qty per code+size equals the OC")["Result"] == "PASS"


def test_export_styles_joins_the_near_miss_and_the_draft_keeps_the_ocs_code(tmp_path, oc_stub):
    brand = dict(BRAND, export_styles={NEAR.split()[0]: NEAR_EXPORT.split()[0]})
    po, review, checks = draft(tmp_path, brand=brand)
    assert not [c for c in checks if c["Check"] == oe.NEAR_CHECK]
    c = check(checks, oe.TRANSLATED_CHECK)
    assert c["Result"] == "INFO" and f"{NEAR}: MAIN-SHOES.xlsx row 3 (99S) prints style {NEAR_EXPORT.split()[0]}" \
        in c["Detail"]
    assert set(cells(review, NEAR, "Title")["Source"]) == {EXPORT}
    assert set(cells(review, NEAR, poxlsx.CODE)["Value"]) == {NEAR}   # the OC's code, never the export's
    assert check(checks, "Qty per code+size equals the OC")["Result"] == "PASS"
    assert check(checks, oe.MATCH_CHECK)["Detail"].startswith("5 of 5")


def test_the_near_miss_kinds(tmp_path):
    assert oe.one_off("ZQ7K415X0P98", "ZQ7K4015X0P98")       # a character added
    assert oe.one_off("ZQ7K4015X0P98", "ZQ7K415X0P98")       # dropped
    assert oe.one_off("ZQ7K415X0P98", "ZQ7K416X0P98")        # changed
    assert oe.one_off("ZQ7K415X0P98", "ZQ7K145X0P98")        # two neighbours swapped
    assert not oe.one_off("ZQ7K415X0P98", "ZQ7K415X0P98")
    assert not oe.one_off("ZQ7K415X0P98", "ZQ7K4016X0P98")   # two apart
    ex = dict(all=[dict(code="ZQ7K4015X0P98 998", where="w")])
    assert oe.near_misses(["ZQ7K415X0P98 999"], ex) == {}    # another colour is another product


def test_an_oc_line_no_export_joins_takes_nothing_from_them_and_says_so(tmp_path, oc_stub):
    _, review, checks = draft(tmp_path)
    for column in ("Title", "Type", "Option1 Value"):
        assert EXPORT not in set(cells(review, NEAR, column)["Source"])
    assert check(checks, oe.OC_ONLY_CHECK)["Detail"] == f"1 code(s), drafted without order export data: {NEAR}"


def test_wrong_exports_for_the_oc_stop_the_draft(tmp_path, oc_stub):
    path = write_export(tmp_path / "OTHER.xlsx", [
        ex_row("99S", PRE_ONLY, "NOIR", "Long Bag", 654, 2109, "LEATHER GOODS WOMAN", "LARGE LEATHER GOOD",
               "CROSS BODY", [("TU", 2)])])
    po, _, checks = draft(tmp_path, paths=[path])
    assert po is None and [c["Check"] for c in service.blocking(checks)] == [oe.MATCH_CHECK]


def test_two_rows_of_one_style_colour_in_a_file_use_the_first_and_warn(tmp_path, oc_stub):
    first = ex_row("99S", FLATS, "NOIR", "Atelier Flats", 321, 789, "SHOES WOMAN", "BALLERINAS", "BALLERINAS",
                   SHOE_SIZES)
    path = write_export(tmp_path / "MAIN-SHOES.xlsx", [first, dict(first, name="Other Flats")])
    oc_stub["docs"] = _docs([dict(OC_LINES[0])])
    _, review, checks = draft(tmp_path, paths=[path])
    assert check(checks, oe.DUP_CHECK)["Detail"] == f"{FLATS}: MAIN-SHOES.xlsx rows 2 and 3, row 2 used"
    assert set(cells(review, FLATS, "Title")["Value"]) == {"Atelier Flats in Noir"}


def test_the_brands_colour_spelling_respells_an_export_colour(tmp_path, oc_stub):
    oc_stub["docs"] = _docs([dict(OC_LINES[0])])
    _, review, _ = draft(tmp_path, brand=dict(BRAND, colour_spelling={"Noir": "Black"}))
    assert set(cells(review, FLATS, "Title")["Value"]) == {"Atelier Flats in Black"}
    assert all("colour words from MAIN-SHOES.xlsx's 'Noir'" in w for w in cells(review, FLATS, "Title")["Why"])


def test_an_export_category_maps_a_type_its_subcategory_does_not(tmp_path, oc_stub):
    d = tmp_path / "cat"
    d.mkdir()
    path = write_export(d / "MAIN-SHOES.xlsx", [
        ex_row("99S", FLATS, "NOIR", "Wedge Sandals", 321, 789, "SHOES WOMAN", "MULE", "HEEL MULES", SHOE_SIZES)])
    oc_stub["docs"] = _docs([dict(OC_LINES[0])])
    _, review, _ = draft(tmp_path, paths=[path])
    x = cells(review, FLATS, "Type")
    assert set(x["Value"]) == {"WOMEN SHOES SANDALS"} and set(x["Source"]) == {EXPORT}
    assert all("Category 'MULE' -> SHOES SANDALS (brand subcategory_types, gender WOMEN)" in w for w in x["Why"])
    _, review, _ = draft(tmp_path, brand=dict(BRAND, subcategory_types={}), paths=[path])
    (why,) = set(cells(review, FLATS, "Type")["Why"])
    assert "Subcategory 'HEEL MULES' or Category 'MULE' (MAIN-SHOES.xlsx row 2 (99S))" in why


# ---- the gate and the reader -------------------------------------------------------------------------------------
def test_the_summary_formulas_must_sum_exactly_the_rows(tmp_path, oc_stub):
    rows = [ex_row("99S", FLATS, "NOIR", "Atelier Flats", 321, 789, "SHOES WOMAN", "BALLERINAS", "BALLERINAS",
                   SHOE_SIZES)]
    ok = write_export(tmp_path / "ok.xlsx", rows)
    ex, checks = oe.load([ok], BRAND)
    assert ex is not None and check(checks, oe.TOTALS_CHECK)["Result"] == "PASS"
    assert "Total Units sums rows 2-2; Order Total sums rows 2-2; Excel never calculated them" in \
        check(checks, oe.TOTALS_CHECK)["Detail"]
    short = write_export(tmp_path / "short.xlsx", rows + [dict(rows[0], style="ZQ3A9909AB12")], shift=-1)
    oc_stub["docs"] = _docs([dict(OC_LINES[0])])
    po, _, checks = draft(tmp_path, paths=[short])
    assert po is None
    assert [(c["Check"], c["Detail"]) for c in service.blocking(checks)] == [
        (oe.TOTALS_CHECK, f"short.xlsx: Total Units on its Summary tab sums NuORDER Order Data!Q2:Q2, but the rows are "
                          f"NuORDER Order Data!Q2:Q3: rows were added or removed"),
        (oe.TOTALS_CHECK, f"short.xlsx: Order Total on its Summary tab sums NuORDER Order Data!P2:P2, but the rows are "
                          f"NuORDER Order Data!P2:P3: rows were added or removed")]


def test_saved_summary_values_must_equal_the_rows(tmp_path, oc_stub):
    rows = [ex_row("99S", FLATS, "NOIR", "Atelier Flats", 321, 789, "SHOES WOMAN", "BALLERINAS", "BALLERINAS",
                   SHOE_SIZES)]
    ex, checks = oe.load([write_export(tmp_path / "ok.xlsx", rows, summary=(3, 963))], BRAND)
    assert ex is not None and "Total Units 3; Order Total 963" in check(checks, oe.TOTALS_CHECK)["Detail"]
    for bad, what in (((4, 963), "Total Units 4 on its Summary tab, but its rows add up to 3"),
                      ((3, 964), "Order Total 964 on its Summary tab, but its rows add up to 963")):
        ex, checks = oe.load([write_export(tmp_path / "bad.xlsx", rows, summary=bad)], BRAND)
        assert ex is None and [c["Detail"] for c in checks] == [f"bad.xlsx: {what}"]


def test_no_summary_is_a_warn_not_a_gate(tmp_path):
    rows = [ex_row("99S", FLATS, "NOIR", "Atelier Flats", 321, 789, "SHOES WOMAN", "BALLERINAS", "BALLERINAS",
                   SHOE_SIZES)]
    ex, checks = oe.load([write_export(tmp_path / "x.xlsx", rows, summary=None)], BRAND)
    assert ex is not None and check(checks, oe.TOTALS_CHECK)["Result"] == "WARN"


@pytest.mark.parametrize("make, says", [
    (lambda p: p.write_bytes(b"%PDF-1.4"), "x.xlsx: not an .xlsx workbook"),
    (lambda p: write_export(p, [ex_row("99S", FLATS, "NOIR", "F", 321, 789, "S", "B", "B", SHOE_SIZES)],
                            head=[h.replace("Style Number", "Style") for h in HEAD]), "x.xlsx: no sheet headed"),
    (lambda p: write_export(p, [ex_row("99S", FLATS, "NOIR", "F", 321, 789, "S", "B", "B", [("36", 1.5)])],
                            summary=None), "x.xlsx row 2 ZQ3A9901AB12 size 36: quantity 1.5 is not a whole number"),
])
def test_an_export_that_cannot_be_read_stops_the_draft_naming_the_file(tmp_path, oc_stub, make, says):
    make(tmp_path / "x.xlsx")
    po, review, checks = draft(tmp_path, paths=[str(tmp_path / "x.xlsx")])
    assert po is None and review.empty   # refused before any line is drafted, as every other input problem is
    (c,) = service.blocking(checks)
    assert c["Check"] == oe.READ_CHECK and c["Detail"].startswith(says), c


def test_files_of_one_name_are_told_apart_by_their_folder(tmp_path):
    rows = [ex_row("99S", FLATS, "NOIR", "Atelier Flats", 321, 789, "SHOES WOMAN", "BALLERINAS", "BALLERINAS",
                   SHOE_SIZES)]
    for d in ("Main", "PRE"):
        (tmp_path / d).mkdir()
    a = write_export(tmp_path / "Main" / "RTW.xlsx", rows)
    b = write_export(tmp_path / "PRE" / "RTW.xlsx", [dict(rows[0], season="99W")])
    ex, _ = oe.load([a, b], BRAND)
    assert [f["label"] for f in ex["files"]] == ["Main/RTW.xlsx", "PRE/RTW.xlsx"]
    assert ex["rows"][FLATS]["where"] == "Main/RTW.xlsx row 2 (99S)"


def test_export_seasons_genders_and_colours():
    assert oe.season_of("99S") == "S/S 99" and oe.season_of("99W") == "F/W 99" and oe.season_of("CARRY OVER") is None
    assert oe.gender_of("SHOES WOMAN", "") == "WOMEN" and oe.gender_of("PRET A PORTER", "MEN") == "MEN"
    assert oe.gender_of("PRET A PORTER", "PRET A PORTER") is None
    assert oe.house_colour("TERRE D'OCRE") == "Terre D'Ocre" and oe.house_colour("GRIS PALE 9") == "Gris Pale 9"
    assert oe.key_for(dict(join_key="{style} {colour_code}", colour_codes={"NOIR": "X"}), "ZQ1", "999") == "ZQ1 999"


# ---- the brand config ----------------------------------------------------------------------------------------------
CFG = ("vendor: X\nadapter: otb\noc_label: MM\nsku_prefix: {S/S: XS}\ncost_multiplier: 1.5\ncost_currency: EUR\n"
       "margin_floor: 2.5\n")


def test_export_styles_and_subcategory_types_are_read_and_checked_at_load():
    cfg = brandm.from_text(CFG + yaml.safe_dump({"export_styles": {"zq7k415x0p98": "ZQ7K4015X0P98"},
                                                 "subcategory_types": {"heel  mules": "SHOES SANDALS",
                                                                       "Ballerinas": ["SHOES BALLERINAS"]}}), "t")
    assert cfg["export_styles"] == {"ZQ7K415X0P98": "ZQ7K4015X0P98"}
    assert cfg["subcategory_types"] == {"HEEL MULES": "SHOES SANDALS", "BALLERINAS": ["SHOES BALLERINAS"]}


@pytest.mark.parametrize("extra, says", [
    ({"export_styles": {"ZQ1": "ZQ1"}}, "the same on both sides: ZQ1"),
    ({"export_styles": {"ZQ1": "ZQ3", "ZQ2": "ZQ3"}}, "named for two OC styles: ZQ3"),
    ({"export_styles": ["ZQ1"]}, "export_styles is a list of 'OC style: the style the order exports print' lines"),
    ({"export_styles": {"ZQ1": True}}, "export_styles is a list of"),
    ({"subcategory_types": {"MULE": 3}}, "subcategory_types is a list of 'Subcategory or Category: Type' lines"),
    ({"subcategory_types": {"MULE": []}}, "subcategory_types is a list of"),
    ({"export_style": {"ZQ1": "ZQ2"}}, "unknown key 'export_style'"),
])
def test_a_bad_export_styles_or_subcategory_types_fails_the_load(extra, says):
    with pytest.raises(brandm.BrandError, match=None) as e:
        brandm.from_text(CFG + yaml.safe_dump(extra), "t")
    assert says in str(e.value)


# ---- the page --------------------------------------------------------------------------------------------------------
def test_the_page_takes_several_exports_and_hands_each_to_the_draft_under_its_own_name(tmp_path, monkeypatch):
    from pathlib import Path
    import pandas as pd
    import test_oc_page as page
    from streamlit.testing.v1 import AppTest
    seen = []
    monkeypatch.setattr(service, "draft", lambda oc, cat, cfg, **kw: seen.append(
        [(Path(p).name, Path(p).read_bytes()) for p in kw["order_exports"] or []]) or
        (None, pd.DataFrame(), [dict(Check="A gate", Result="FAIL", Detail="x")]))
    page._brands(tmp_path, monkeypatch)
    at = AppTest.from_file(str(page.PAGE), default_timeout=60)
    at.run()
    up = at.file_uploader(key="w_exports")
    assert up.proto.multiple_files and "MAIN and PRE order exports" in up.label
    at.file_uploader(key="w_catalog").set_value(page.CATALOG)
    at.file_uploader(key="w_oc").set_value(("oc.pdf", b"%PDF-1.4", "application/pdf")).run()
    page._choose(at)
    xlsx = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    at.file_uploader(key="w_exports").set_value([("RTW.xlsx", b"main", xlsx), ("RTW.xlsx", b"pre", xlsx)]).run()
    page.pick_season(at)
    (build,) = [b for b in at.button if b.label == "Build draft PO"]
    build.click().run()
    assert not at.exception and seen == [[("RTW.xlsx", b"main"), ("RTW (2).xlsx", b"pre")]]
