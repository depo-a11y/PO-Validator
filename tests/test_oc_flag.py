"""FLAG rows: a line the tool cannot place with certainty is drafted for a person to write (its quantity, cost and sizes
filled, its code as printed or blank, the reason in the Flag column), and finalize refuses it until it is written.
Synthetic data only."""
import csv

import openpyxl
import pytest

import test_oc_sheet as tsheet
import test_oc_tool as base
from oc import brand as brandm, catalog as catm, complete, finalize, poxlsx, service
from oc.adapters.sheet import _prints as sheet_prints
from oc.draft import FLAG_CHECK, _why_unknown, build, oc_lines
from oc.poxlsx import CODE, FLAG_COL, OC_LINE
from oc.util import size_alias

LIVE = (("1", "Test Tee in Black", "ZZ01 BK", "BLACK"), ("2", "Test Tee in Navy", "ZZ01 NV", "NAVY"),
        ("3", "Test Tee in Sand", "ZZ02 SD", "SAND"), ("4", "Test Tee in Sand", "ZZ02 SA", "SAND"),
        ("5", "Test Polo in Olive", "ZZ03 OL", "OLIVE"))


def _cat(tmp_path, live=LIVE):
    rows = []
    for pid, title, code, colour, *status in live:
        for i, size in enumerate(["S", "M"]):
            rows.append(base._variant(pid, title, "MEN CLOTHING T-SHIRTS SHORT SLEEVE", (status or ["Active"])[0], code,
                                      colour, size,
                                      f"ZXFW26{pid}{i}", "300.00", "300.00", "87.37", i == 0, vendor="TEST BRAND"))
    p = tmp_path / "catalog.csv"
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=base.CAT_COLS)
        w.writeheader()
        w.writerows(rows)
    return catm.load(str(p))


def _brand(**kw):
    d = dict(base.BRAND, vendor="TEST BRAND", join_key="{style} {colour_code}", colour_codes={"Black": "BK"})
    d.update(kw)
    return brandm.with_season(brandm.from_mapping(d, "test config", "t"), d["season"])


def _docs(*lines, doc="D1"):
    ls = [dict(line_no=i + 1, style=s, fabric=None, colour=c, product_class="T-SHIRT", sizes={"S": 1, "M": 2}, qty=3,
               price=10.0, line_value=30.0) for i, (s, c) in enumerate(lines)]
    return [dict(doc=doc, collection="TEST", gender="MEN", total_qty=3 * len(ls), net=30.0 * len(ls), currency="EUR",
                 label=None, lines=ls)]


def _build(tmp_path, docs, brand):
    return build(docs, brand, _cat(tmp_path), base._hist(), base._tags())


def _flags(rows):
    return [(r[CODE], r["Option2 Value"], r["Order Qty"], r["Wholesale Price"], r[FLAG_COL])
            for r in rows if r["Command"] == "FLAG"]


def _by(checks):
    return {c["Check"]: c for c in checks}


# ---- the FLAG row itself -----------------------------------------------------------------------------------------
def test_a_flag_row_fills_what_is_certain_and_leaves_the_rest_for_a_person(tmp_path):
    rows, review, checks, fills = _build(tmp_path, _docs(("ZZ09", "Black")),
                                         _brand(flag_lines=[dict(code="ZZ09 BK", reason="a reorder; check the code")]))
    assert _flags(rows) == [("ZZ09 BK", "S", 1, 10.0, "a reorder; check the code"),
                            ("ZZ09 BK", "M", 2, 10.0, "a reorder; check the code")]
    assert all(r.get("Variant SKU") is None and r.get("Title") is None and r.get("Type") is None for r in rows)
    assert {fills[(i, k)] for i in range(len(rows)) for k in poxlsx.PO_HEADER if k} == {"amber"}
    assert {x["Value"] for x in review if x["Column"] == FLAG_COL} == {"a reorder; check the code"}
    assert _by(checks)[FLAG_CHECK]["Result"] == "WARN" and "ZZ09 BK (D1 line 1)" in _by(checks)[FLAG_CHECK]["Detail"]
    assert _by(checks)["Qty per code+size equals the OC"]["Result"] == "PASS"
    assert _by(checks)["PO Order Qty and Total Order equal the OC"]["Result"] == "PASS"


def test_service_draft_still_gives_a_workbook_with_flag_rows(tmp_path):
    path = tsheet.order_sheet_file(tmp_path / "o.xlsx")
    cfg = brandm.with_season(tsheet.order_sheet_cfg(), "S/S 27")
    cfg["flag_lines"] = [dict(code="ZZ-AW-002-03", reason="ask the agent")]
    po, review, checks = service.draft(str(path), _write_cat(tmp_path), cfg)
    assert po is not None and not service.blocking(checks)
    ws = openpyxl.load_workbook(__import__("io").BytesIO(po))["Sheet1"]
    head = [c.value for c in ws[1]]
    assert head[-2:] == [FLAG_COL, OC_LINE] and head == poxlsx.PO_HEADER
    got = {(ws.cell(r, head.index("Command") + 1).value, ws.cell(r, head.index(FLAG_COL) + 1).value)
           for r in range(2, ws.max_row + 1)}
    assert ("FLAG", "ask the agent") in got and ("NEW", None) in got


def _write_cat(tmp_path):
    _cat(tmp_path)
    return str(tmp_path / "catalog.csv")


# ---- (c) placeholder codes ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("style", ["TBU", "tbc", "TBA"])
def test_a_placeholder_style_is_a_flag_row_with_its_code_blank(tmp_path, style):
    rows, _, checks, _ = _build(tmp_path, _docs((style, "Black")), _brand())
    assert [(c, s) for c, s, *_ in _flags(rows)] == [(None, "S"), (None, "M")]
    assert "a placeholder (placeholder_codes)" in rows[0][FLAG_COL]
    assert _by(checks)["Qty per code+size equals the OC"]["Result"] == "PASS"


def test_placeholder_codes_is_the_brands_own_list(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("TBU", "Black"), ("ZZ09", "Black")), _brand(placeholder_codes=["ZZ09"]))
    assert {r["Command"] for r in rows if r[CODE] == "TBU BK"} == {"NEW"}
    assert [c for c, *_ in _flags(rows)] == [None, None]


# ---- (d) flag_lines ----------------------------------------------------------------------------------------------
def test_flag_lines_by_document_flags_every_line_of_it(tmp_path):
    docs = _docs(("ZZ09", "Black"), ("ZZ08", "Black"), doc="R-77")
    rows, _, _, _ = _build(tmp_path, docs, _brand(flag_lines=[dict(doc="R-77", reason="a reorder")]))
    assert {r["Command"] for r in rows} == {"FLAG"} and {r[FLAG_COL] for r in rows} == {"a reorder"}


def test_flag_lines_by_printed_style_and_not_another(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ09", "Black"), ("ZZ08", "Black")),
                           _brand(flag_lines=[dict(code="zz09", reason="why")]))
    assert {(r[CODE], r["Command"]) for r in rows} == {("ZZ09 BK", "FLAG"), ("ZZ08 BK", "NEW")}


@pytest.mark.parametrize("bad", [[dict(code="A")], [dict(reason="x")], [dict(code="A", doc="B", reason="x")],
                                 [dict(code="A", reason="")], [dict(code="", reason="x")], "A", [dict(code=True, reason="x")]])
def test_flag_lines_must_name_a_code_or_doc_and_a_reason(bad):
    with pytest.raises(brandm.BrandError, match="flag_lines is a list of lines for a person to write"):
        _brand(flag_lines=bad)


@pytest.mark.parametrize("bad", ["TBU", [""], [3]])
def test_placeholder_codes_is_a_list_of_codes(bad):
    with pytest.raises(brandm.BrandError, match="placeholder_codes is a list of style codes"):
        _brand(placeholder_codes=bad)


def test_colour_codes_live_is_true_or_false():
    with pytest.raises(brandm.BrandError, match="colour_codes_live"):
        _brand(colour_codes_live="yes")


# ---- (a) an ambiguous join ---------------------------------------------------------------------------------------
def test_an_ambiguous_join_is_a_flag_row_naming_the_candidates(tmp_path):
    cat = [("3", "Test Tee in Sand", "ZZ02 SD", "SAND"), ("4", "Test Tee in Sand", "ZZ02 SD", "SAND")]
    rows, _, checks, _ = build(_docs(("ZZ02", "Black")), _brand(join_key="{style} SD"), _cat(tmp_path, cat),
                               base._hist(), base._tags())
    assert {r["Command"] for r in rows} == {"FLAG"} and {r[CODE] for r in rows} == {"ZZ02 SD"}
    assert "is more than one live product" in rows[0][FLAG_COL] and "MERGE onto its ID" in rows[0][FLAG_COL]
    assert _by(checks)["Join key resolves to one live product"]["Result"] == "WARN"
    assert not [c for c in checks if c["Result"] == "FAIL"]


# ---- (b) a colour with no code: join_key_alt ---------------------------------------------------------------------
def test_an_unmapped_colour_joins_by_join_key_alt_as_an_amber_merge(tmp_path):
    rows, review, checks, fills = _build(tmp_path, _docs(("ZZ03", "Olive")),
                                         _brand(join_key_alt="{style} OL"))
    assert {(r["Command"], r[CODE]) for r in rows} == {("MERGE", "ZZ03 OL")}
    ids = [x for x in review if x["Column"] == "ID"]
    assert ids and {x["Colour"] for x in ids} == {"amber"}
    assert all("joined by join_key_alt as ZZ03 OL" in x["Why"] for x in ids)
    assert not [c for c in checks if c["Result"] == "FAIL"]


def test_an_unmapped_colour_whose_alt_is_not_live_is_flagged(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ07", "Olive")), _brand(join_key_alt="{style} OL"))
    assert {r["Command"] for r in rows} == {"FLAG"} and {r[CODE] for r in rows} == {None}
    assert "colour 'Olive' has no code" in rows[0][FLAG_COL] and "ZZ07 OL is not live" in rows[0][FLAG_COL]


def test_oc_lines_never_refuses_a_file_for_one_colour():
    lines = oc_lines(_docs(("ZZ01", "Black"), ("ZZ01", "Teal")), _brand())
    assert [(l["code"], l.get("unmapped")) for l in lines] == [("ZZ01 BK", None), ("", "Teal")]


# ---- (e) colour_codes_live ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("style, colour, said", [
    ("ZZ01", "Navy", "possible match: test-tee-in-navy (ZZ01 NV, ID 2), the one live product of style ZZ01 titled in Navy"),
    ("ZZ02", "Sand", "live products of style ZZ02 titled in Sand: ZZ02 SA, ZZ02 SD, more than one"),
    ("ZZ01", "Teal", "no live product of style ZZ01 is titled in Teal"),
], ids=["one live product in the colour", "two live products in the colour", "none in the colour"])
def test_colour_codes_live_only_ever_suggests_never_merges(tmp_path, style, colour, said):
    rows, _, _, _ = _build(tmp_path, _docs((style, colour)), _brand(colour_codes_live=True))
    assert {(r["Command"], r[CODE]) for r in rows} == {("FLAG", None)}
    assert said in rows[0][FLAG_COL]


def test_without_colour_codes_live_the_colour_is_flagged(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ01", "Navy")), _brand())
    assert {r["Command"] for r in rows} == {"FLAG"}


# ---- finalize refuses FLAG rows and NEW rows with no code ---------------------------------------------------------
def _po_with(tmp_path, change):
    po = base._finalize_po(tmp_path)
    wb = openpyxl.load_workbook(po)
    ws = wb.active
    head = [c.value for c in ws[1]]
    for k, v in change.items():
        ws.cell(2, head.index(k) + 1).value = v
    wb.save(po)
    return po


def test_finalize_refuses_a_flag_row(tmp_path):
    po = _po_with(tmp_path, {"Command": "FLAG"})
    checks = finalize.run(po, base.BRAND, catm.load(base_catalog(tmp_path)), str(tmp_path / "run-"))
    f = _by(checks)["Every PO row is NEW or MERGE"]
    assert f["Result"] == "FAIL" and "FLAG row(s) [2] are left for a person" in f["Detail"]
    assert sorted(c["Check"] for c in checks if c["Result"] == "FAIL") == [
        "All or nothing: no upload or delivery file written", "Every PO row is NEW or MERGE"]   # read as no MERGE


def test_finalize_refuses_a_new_row_with_no_code(tmp_path):
    po = _po_with(tmp_path, {CODE: None})
    checks = finalize.run(po, base.BRAND, catm.load(base_catalog(tmp_path)), str(tmp_path / "run-"))
    f = _by(checks)[finalize.NO_CODE_CHECK]
    assert f["Result"] == "FAIL" and f["Detail"].startswith("rows [2] have no")


def base_catalog(tmp_path):
    _cat(tmp_path)
    return str(tmp_path / "catalog.csv")


# ---- (f) cm sizes, (h) one identifier per line, (j) the unknown-size text -----------------------------------------
@pytest.mark.parametrize("a, b", [("80cm", "80"), ("85 CM", "85"), ("90.5cm", "90.5")])
def test_a_cm_size_is_the_same_size_as_its_number(a, b):
    assert size_alias(a) == size_alias(b)


def test_a_cm_size_takes_the_live_products_own_name(tmp_path):
    live = [("1", "Test Belt in Black", "ZZ05 BK", "BLACK")]
    rows_cat = []
    for i, size in enumerate(["80", "85"]):
        rows_cat.append(base._variant("1", "Test Belt in Black", "MEN ACCESSORIES BELTS", "Active", "ZZ05 BK", "BLACK",
                                      size, f"ZX{i}", "300.00", "300.00", "87.37", i == 0, vendor="TEST BRAND"))
    p = tmp_path / "belt.csv"
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=base.CAT_COLS)
        w.writeheader()
        w.writerows(rows_cat)
    docs = _docs(("ZZ05", "Black"))
    docs[0]["lines"][0]["sizes"] = {"80cm": 1, "85cm": 2}
    rows, _, _, _ = build(docs, _brand(), catm.load(str(p)), base._hist(), base._tags())
    assert live and {(r["Option2 Value"], r["Order Qty"]) for r in rows} == {("80", 1), ("85", 2)}


def test_a_string_hs_code_is_every_ordered_sizes_code(tmp_path):
    docs = _docs(("ZZ09", "Black"))
    docs[0]["lines"][0]["hs_code"] = "0000.00.0000"
    rows, _, _, _ = _build(tmp_path, docs, _brand())
    assert {r["Variant Metafield: HS Code"] for r in rows} == {"0000.00.0000"}


def test_the_unknown_size_text_says_when_the_brand_is_live_but_unsized():
    assert _why_unknown("T.36", set(), True) == "no live product of the brand carries a size name, and it is in no size system"
    assert _why_unknown("T.36", set(), False) == "the brand has no live product and it is in no size system"
    assert _why_unknown("T.36", {"S"}, True) == "no live product of the brand carries it"


# ---- (g) a Sizing column picks each row's name from a stacked size header ------------------------------------------
def _stacked(path, sizing=("XS, S", "44, 46"), q=((1, 2, 0), (0, 1, 3))):
    head = [None, "Image", "Season / Line", "Category", "Product name", "Product model", "Fabric name", "Made in", "Bulk",
            "XS\n44", "S\n46", "TALL XXL", "Sizing", "Total QTY", "Wholesale price", "Suggested retail price",
            "Wholesale total", "Suggested retail total"]
    lines = []
    for i, (sz, qs) in enumerate(zip(sizing, q)):
        lines.append([None, None, "FW", "Jersey", "TEE", f"ZZ-AW-00{i + 1}", "JERSEY", "Portugal", None, *qs, sz,
                      sum(qs), 10.0, 30.0, 10.0 * sum(qs), 30.0 * sum(qs)])
    tq, tv = sum(map(sum, q)), 10.0 * sum(map(sum, q))
    rows = [[], [None, "TEST HOUSE", None, None, None, None, None, None, "ORDER SHEET"], [],
            [None, "Order number", "#880001", None, "Line", "-"], [None, "Order date", "29/01/2099"],
            [None, "Customer", "MARAIS", None, None, None, None, "Discount 0% (EUR)", 0], [], head,
            [None] * 14 + ["EUR", "EUR", "EUR", "EUR"], *lines,
            [None, "TOTAL", None, None, None, None, None, None, 0, None, None, None, None, tq, None, None, tv, 0]]
    return tsheet.write_xlsx(path, rows)


def _sizing_cfg():
    data = {k: v for k, v in base.BRAND.items() if k != "oc_label"}
    data.update(vendor="TEST BRAND", adapter="sheet", join_key="{style}", oc_supplier="TEST HOUSE",
                sheet=dict(platform="order_sheet", currency="EUR", sheet_name="Order", columns=dict(sizing="Sizing")))
    return brandm.from_mapping(data, "test config", "test")


def test_a_sizing_column_names_each_rows_size_by_position(tmp_path):
    path = _stacked(tmp_path / "o.xlsx", ("XS, S, TALL XXL", "44, 46"), q=((1, 2, 4), (0, 1, 0)))
    docs, checks, _ = service.read_oc(path, _sizing_cfg())
    assert docs and not service.fails(checks)
    assert [l["sizes"] for l in docs[0]["lines"]] == [{"XS": 1, "S": 2, "TALL XXL": 4}, {"46": 1}]


@pytest.mark.parametrize("head, name, want", [("OS XS 44 40 28", "44", True), ("TALL XXL", "TALL XXL", True),
                                              ("TALL XXL", "XXL TALL", False), ("XS XS", "X", False),
                                              ("S 46 41", "4", False)])
def test_a_stacked_header_prints_a_name_as_a_run_of_its_words(head, name, want):
    assert sheet_prints(head, name) is want


@pytest.mark.parametrize("sizing, q, want", [
    (("XS, S", "44, 46"), ((1, 2, 0), (0, 1, 3)), "quantity 3 under size column"),
    (("XS, S", "44, 50"), ((1, 2, 0), (0, 1, 0)), "names size '50' for the column headed"),
], ids=["a quantity past the row's names", "a name its header does not print"])
def test_a_sizing_column_that_does_not_fit_its_header_is_a_problem(tmp_path, sizing, q, want):
    got = tsheet.problems(_stacked(tmp_path / "o.xlsx", sizing, q), _sizing_cfg())
    assert any(want in p for p in got), got


# ---- complete reads a draft with FLAG rows and colour joins --------------------------------------------------------
def test_complete_keys_a_colour_join_as_the_draft_did_and_leaves_flag_rows_alone(tmp_path):
    docs = _docs(("ZZ03", "Olive"), ("TBU", "Black"), ("TBC", "Black"))
    brand = _brand(join_key_alt="{style} OL")
    cat = _cat(tmp_path)
    rows, _, _, _ = build(docs, brand, cat, base._hist(), base._tags())
    assert ("MERGE", "ZZ03 OL") in {(r["Command"], r[CODE]) for r in rows}
    po = tmp_path / "po.xlsx"
    base._hand_po(po, rows)
    done = _by(complete.run(str(po), docs, brand, cat, base._hist(), base._tags(), str(tmp_path / "done.xlsx")))
    assert done["Qty per code+size equals the OC"]["Result"] == "PASS", done["Qty per code+size equals the OC"]
    _, after = poxlsx.read_po(str(tmp_path / "done.xlsx"))
    assert all(r.get("Variant SKU") is None for r in after if r["Command"] == "FLAG")


# ---- what the mutants found unpinned -------------------------------------------------------------------------------
def test_colour_codes_live_never_suggests_an_archived_product(tmp_path):
    cat = _cat(tmp_path, [("6", "Test Tee in Navy", "ZZ04 NV", "NAVY", "Archived")])
    rows, _, _, _ = build(_docs(("ZZ04", "Navy")), _brand(colour_codes_live=True), cat, base._hist(), base._tags())
    assert {(r["Command"], r[CODE]) for r in rows} == {("FLAG", None)}
    assert "no live product of style ZZ04 is titled in Navy" in rows[0][FLAG_COL]


def test_without_colour_codes_live_a_flag_suggests_nothing(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ01", "Navy")), _brand())
    assert rows[0][FLAG_COL] == ("colour 'Navy' has no code in the brand config's colour_codes: write the code (MERGE "
                                 "onto a live product, or NEW)")


def test_colour_codes_live_never_reads_a_style_with_a_suffix_as_this_one(tmp_path):
    cat = _cat(tmp_path, [("8", "Test Tee in Grey", "ZZ01-2-GR", "GREY")])
    rows, _, _, _ = build(_docs(("ZZ01", "Grey")), _brand(join_key="{style}-{colour_code}", colour_codes_live=True),
                          cat, base._hist(), base._tags())
    assert "no live product of style ZZ01 is titled in Grey" in rows[0][FLAG_COL]


def test_an_unmapped_colour_whose_alt_is_two_live_products_is_flagged_naming_them(tmp_path):
    cat = _cat(tmp_path, [("3", "Test Tee in Sand", "ZZ02 SD", "SAND"), ("4", "Test Tee in Sand", "ZZ02 SD", "SAND")])
    rows, _, _, _ = build(_docs(("ZZ02", "Teal")), _brand(join_key_alt="{style} SD"), cat, base._hist(), base._tags())
    assert {(r["Command"], r[CODE]) for r in rows} == {("FLAG", "ZZ02 SD")}
    assert "is more than one live product" in rows[0][FLAG_COL]


def test_two_placeholder_lines_stay_two_flagged_lines_and_are_not_a_repeated_key(tmp_path):
    rows, _, checks, _ = _build(tmp_path, _docs(("TBU", "Black"), ("TBU", "Black")), _brand())
    assert _by(checks)[FLAG_CHECK]["Detail"].startswith("2 line(s)")
    assert "Each join key on one OC line" not in _by(checks) and len(rows) == 4


def test_a_flagged_line_keeps_its_join_key_code_though_join_key_alt_is_live(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ03", "Black")),
                           _brand(join_key_alt="{style} OL", flag_lines=[dict(code="ZZ03 BK", reason="check")]))
    assert {(r["Command"], r[CODE]) for r in rows} == {("FLAG", "ZZ03 BK")}


def test_a_flag_rows_size_name_is_no_clash_with_a_drafted_rows(tmp_path):
    from oc.draft import SIZE_NAMES_CHECK
    one = lambda doc, sizes: dict(doc=doc, collection="TEST", gender="MEN", total_qty=1, net=10.0, currency="EUR",
                                  label=None, lines=[dict(line_no=1, style="ZZ09", fabric=None, colour="Black",
                                                          product_class="T-SHIRT", sizes=sizes, qty=1, price=10.0,
                                                          line_value=10.0)])
    rows, _, checks, _ = _build(tmp_path, [one("D1", {"40": 1}), one("D2", {"IT 40": 1})],
                                _brand(flag_lines=[dict(doc="D2", reason="check")]))
    assert {r["Command"] for r in rows} == {"NEW", "FLAG"} and SIZE_NAMES_CHECK not in _by(checks)


def test_the_cli_reads_an_oc_with_an_unmapped_colour_for_every_command(monkeypatch):
    import types
    from oc import cli
    monkeypatch.setattr(service, "read_oc", lambda *a, **k: (_docs(("ZZ01", "Teal")), [], None))
    monkeypatch.setattr(cli, "_print_checks", lambda c: None)
    assert cli._read(types.SimpleNamespace(oc="oc.xlsx"), _brand())[0][0]["doc"] == "D1"


# ---- review 2026-12-11-buyer-27 ------------------------------------------------------------------------------------
def test_colour_codes_live_reads_the_title_colour_never_the_option_family(tmp_path):
    cat = _cat(tmp_path, [("7", "Test Tee in Charcoal", "ZZ06 CH", "GREY")])
    rows, _, _, _ = build(_docs(("ZZ06", "Grey")), _brand(colour_codes_live=True), cat, base._hist(), base._tags())
    assert "no live product of style ZZ06 is titled in Grey" in rows[0][FLAG_COL]


def test_colour_codes_live_never_reads_a_longer_style_as_this_one(tmp_path):
    cat = _cat(tmp_path, [("8", "Test Tee in Grey", "ZZ012 GR", "GREY"), ("9", "Test Tee in Grey", "ZZ01-GR", "GREY")])
    rows, _, _, _ = build(_docs(("ZZ01", "Grey")), _brand(colour_codes_live=True), cat, base._hist(), base._tags())
    assert "no live product of style ZZ01 is titled in Grey" in rows[0][FLAG_COL]


def test_colour_codes_live_suggests_nothing_when_the_join_key_has_no_separator(tmp_path):
    cat = _cat(tmp_path, [("8", "Test Tee in Grey", "ZZ012GR", "GREY")])
    rows, _, _, _ = build(_docs(("ZZ01", "Grey")), _brand(join_key="{style}{colour_code}", colour_codes_live=True),
                          cat, base._hist(), base._tags())
    assert {r["Command"] for r in rows} == {"FLAG"} and "cannot tell the style from the colour code" in rows[0][FLAG_COL]


@pytest.mark.parametrize("colour", [None, "", "  "])
def test_a_line_with_no_colour_is_a_flag_row_saying_so(tmp_path, colour):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ09", colour)), _brand())
    assert {(r["Command"], r[CODE]) for r in rows} == {("FLAG", None)}
    assert rows[0][FLAG_COL].startswith("no colour printed")


@pytest.mark.parametrize("style", [None, "", "  "])
def test_a_line_with_no_style_is_a_flag_row_saying_so(tmp_path, style):
    rows, _, checks, _ = _build(tmp_path, _docs((style, "Black"), ("ZZ01", "Black")), _brand())
    flagged = [r for r in rows if r["Command"] == "FLAG"]
    assert {r[CODE] for r in flagged} == {None} and len(flagged) == 2
    assert flagged[0][FLAG_COL].startswith("no style code printed")
    assert "None (" not in _by(checks)[FLAG_CHECK]["Detail"] and "no style (D1 line 1)" in _by(checks)[FLAG_CHECK]["Detail"]
    assert {r["Command"] for r in rows if r not in flagged} == {"MERGE"}
    assert _by(checks)["Qty per code+size equals the OC"]["Result"] == "PASS"


def test_a_flag_row_carries_its_oc_line(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ09", "Black"), ("TBU", "Black")), _brand())
    assert sorted((r["Command"], r.get(OC_LINE) or "") for r in rows) == [("FLAG", "D1 line 2"), ("FLAG", "D1 line 2"),
                                                                       ("NEW", ""), ("NEW", "")]


def _flag_po(tmp_path, write=None):
    """Two placeholder lines at two prices drafted to a PO; write={line_no: code} rewrites those FLAG rows' code."""
    docs = _docs(("TBU", "Black"), ("TBC", "Black"))
    docs[0]["lines"][1].update(price=20.0, line_value=60.0)
    docs[0]["net"] = 90.0
    cat = _cat(tmp_path)
    rows, _, _, _ = build(docs, _brand(), cat, base._hist(), base._tags())
    for r in rows:
        n = int(r[OC_LINE].rsplit(" ", 1)[1])
        if write and n in write:
            r[CODE] = write[n]
    po = tmp_path / "po.xlsx"
    base._hand_po(po, rows)
    return docs, cat, str(po), rows


@pytest.mark.parametrize("write", [None, {1: "ZZ0A BK"}, {1: "ZZ0A BK", 2: "ZZ0B BK"}],
                         ids=["both blank", "one written", "both written"])
def test_complete_keys_a_flagged_line_by_its_oc_line_so_a_written_code_meets_it(tmp_path, write):
    docs, cat, po, _ = _flag_po(tmp_path, write)
    done = _by(complete.run(po, docs, _brand(), cat, base._hist(), base._tags(), str(tmp_path / "done.xlsx")))
    for name in ("Qty per code+size equals the OC", "Wholesale equals the OC on every row",
                 "Order Qty and Total Order equal the OC"):
        assert done[name]["Result"] == "PASS", done[name]


def test_complete_never_reads_a_flagged_lines_rrp_onto_a_row_with_no_code_and_no_oc_line(tmp_path):
    docs = _docs(("TBU", "Black"))
    docs[0]["lines"][0].update(rrp=99.0, rrp_currency="AUD")
    cat = _cat(tmp_path)
    rows, _, _, _ = build(docs, _brand(), cat, base._hist(), base._tags())
    for r in rows:   # a person set the rows NEW and cleared the OC Line, the code still blank
        r.update({"Command": "NEW", OC_LINE: None, FLAG_COL: None})
    po = tmp_path / "po.xlsx"
    base._hand_po(po, rows)
    complete.run(str(po), docs, _brand(), cat, base._hist(), base._tags(), str(tmp_path / "done.xlsx"))
    _, done = poxlsx.read_po(str(tmp_path / "done.xlsx"))
    assert {r["Variant Price"] for r in done} == {None}


@pytest.mark.parametrize("write", [None, {1: "ZZ0A BK", 2: "ZZ0B BK"}], ids=["both blank", "both written"])
def test_reconcile_keys_a_flagged_line_by_its_oc_line(tmp_path, write):
    from oc import reconcile
    docs, _, po, _ = _flag_po(tmp_path, write)
    _, rows = poxlsx.read_po(po)
    res = reconcile.compare(rows, rows, docs, brand=_brand())
    assert res["draft_qty_mismatch"] == [] and res["draft_price_diff"] == []


def test_the_resolver_holds_out_a_flagged_line_and_never_a_blank_code(tmp_path):
    seen = {}

    def titler(pending, R):
        seen.update(R.oc)
        return []
    build(_docs(("ZZ09", "Black"), ("ZZ08", "Black"), ("TBU", "Black")),
          _brand(flag_lines=[dict(code="ZZ08 BK", reason="check")]), _cat(tmp_path), base._hist(), base._tags(),
          titler=titler)
    assert sorted(seen) == ["ZZ08 BK", "ZZ09 BK"]


def test_a_line_wide_ean_is_left_out_with_a_warn_and_never_on_every_size(tmp_path):
    docs = _docs(("ZZ09", "Black"))
    docs[0]["lines"][0]["ean"] = "0000000000017"
    rows, _, checks, _ = _build(tmp_path, docs, _brand())
    gtin = "Variant Metafield: Variant.gtin [single_line_text_field]"
    assert all(r.get(gtin) is None for r in rows)
    assert _by(checks)["EANs per size"]["Result"] == "WARN" and "0000000000017" in _by(checks)["EANs per size"]["Detail"]


# ---- Represent: colour codes per style. A guessed code must never draft a NEW duplicate, nor title another colour -----
def test_duplicate_guard_flags_a_new_line_whose_style_is_live_in_its_printed_colour(tmp_path):
    rows, _, checks, _ = _build(tmp_path, _docs(("ZZ01", "Black")),
                                _brand(colour_codes={"Black": "XX"}, duplicate_guard=True))
    assert {r["Command"] for r in rows} == {"FLAG"}
    assert "would duplicate" in rows[0][FLAG_COL] and "ZZ01 BK" in rows[0][FLAG_COL]


def test_without_duplicate_guard_the_line_is_new_as_before(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ01", "Black")), _brand(colour_codes={"Black": "XX"}))
    assert {r["Command"] for r in rows} == {"NEW"}


def test_duplicate_guard_leaves_a_new_colour_of_a_live_style_new(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ01", "Olive")),
                           _brand(colour_codes={"Olive": "XX"}, duplicate_guard=True))
    assert {r["Command"] for r in rows} == {"NEW"}


def test_duplicate_guard_keeps_the_flag_a_line_already_carries(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ01", "Black")),
                           _brand(colour_codes={"Black": "XX"}, duplicate_guard=True,
                                  flag_lines=[dict(code="ZZ01 XX", reason="a reorder; check the code")]))
    assert {r["Command"] for r in rows} == {"FLAG"}
    assert "a reorder; check the code" in rows[0][FLAG_COL] and "would duplicate" not in rows[0][FLAG_COL]


def test_duplicate_guard_never_touches_a_line_that_merges(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ01", "Black")), _brand(duplicate_guard=True))
    assert {r["Command"] for r in rows} == {"MERGE"}


def test_colour_name_printed_titles_a_new_product_in_the_colour_the_order_prints(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ09", "Black")),
                           _brand(colour_codes={"Black": "NV"}, colour_name_printed=True))
    assert {(r["Command"], r["Title"]) for r in rows} == {("NEW", "T-shirt in Black")}


def test_without_colour_name_printed_the_title_colour_comes_from_the_code(tmp_path):
    rows, _, _, _ = _build(tmp_path, _docs(("ZZ09", "Black")), _brand(colour_codes={"Black": "NV"}))
    assert {(r["Command"], r["Title"]) for r in rows} == {("NEW", "T-shirt in NV")}


@pytest.mark.parametrize("key", ["duplicate_guard", "colour_name_printed"])
def test_the_represent_switches_are_true_or_false(key):
    with pytest.raises(brandm.BrandError):
        _brand(**{key: "yes"})


def test_colour_name_printed_wins_over_a_catalog_name_for_the_guessed_code(tmp_path, monkeypatch):
    from oc.resolve import Resolver
    monkeypatch.setattr(Resolver, "_colour_votes", lambda self, code, field: ("Navy", 3, 3, "same style+colour", 0, None))
    monkeypatch.setattr(Resolver, "bar_refusal", lambda self, *a: None)
    on, _, _, _ = _build(tmp_path, _docs(("ZZ09", "Black")), _brand(colour_codes={"Black": "NV"}, colour_name_printed=True))
    off, _, _, _ = _build(tmp_path, _docs(("ZZ09", "Black")), _brand(colour_codes={"Black": "NV"}))
    assert {r["Title"] for r in on} == {"T-shirt in Black"} and {r["Title"] for r in off} == {"T-shirt in Navy"}
    docs = _docs(("ZZ09", "Black"))
    docs[0]["lines"][0]["colour_name"] = "Black"
    oc, _, _, _ = _build(tmp_path, docs, _brand(colour_codes={"Black": "NV"}, colour_name_from_oc=True))
    assert {r["Title"] for r in oc} == {"T-shirt in Navy"}   # colour_name_from_oc stays a fallback (Stone Island)
