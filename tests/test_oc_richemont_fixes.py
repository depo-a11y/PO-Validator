"""Three defects a real Richemont season draft showed, each through service.draft and its Checks:

1. A NEW title takes the order export's Name, not the material a Richemont OC prints where the product class goes.
2. A NEW line whose style the OC misprints is drafted under the store's spelling (export_styles + join_key_alt), and
   every check that compares the PO with the OC keys it that way.
3. Several files of one order (ready-to-wear, bags, shoes) draft as one PO: one SKU sequence, one set of checks.

Synthetic PDFs (tests/oc_synth_richemont.py) and synthetic exports only: every code, name, price and EAN is invented,
the years 2099, seasons 98 and 99."""
import io
import os
import shutil

import pandas as pd
import pytest

import oc_synth_richemont as synth
import test_oc_richemont_exports as rx
import test_oc_tool as base
from oc import cartorder, catalog as catm, complete, draft as draftm, orderexport as oe, poxlsx, reconcile, service
from oc.adapters import richemont
from oc.draft import oc_lines
from oc.poxlsx import CODE
from oc.resolve import EXPORT
from test_oc_orderexport import ex_row, write_export

cfg, pdf, by_check, po_rows = rx.cfg, rx.pdf, rx.by_check, rx.po_rows
PRINTED, STORE, PANTS, PANTS_LIVE, BIKER = rx.PRINTED, rx.STORE, rx.PANTS, rx.PANTS_LIVE, rx.BIKER
TITLE_CHECK = "One manufacture code per NEW title (Matrixify groups NEW rows by Title)"
QTY_CHECK = "Qty per code+size equals the OC"
TOTAL_CHECK = "PO Order Qty and Total Order equal the OC"
# Two shoes whose OC description prints only their material, as Richemont prints it, in one colour.
MULE, SLING = "ZZ3M0011C011Z Z11", "ZZ3G0012C011Z Z11"
SHOES = [("ZZ3M0011C011ZZ1137", ["TEST SUEDE,", "NOIR TEST, 37"], 1, 1487.0, 523.17),
         ("ZZ3G0012C011ZZ1138", ["TEST SUEDE,", "NOIR TEST, 38"], 2, 1489.0, 487.63)]
SUEDE = ("TEST SUEDE", [MULE, SLING])


def fails(checks):
    return [c["Check"] for c in checks if c["Result"] == "FAIL"]


def catalog(tmp_path, products=(("72", "Test Biker Jacket in Black", "WOMEN CLOTHING JACKETS LEATHER", BIKER),)):
    """A live catalog of `products` (id, title, Type, code), each in sizes 38 and 40, season F/W 98."""
    rows = []
    for pid, title, ptype, code in products:
        for i, s in enumerate(["38", "40"]):
            r = base._variant(pid, title, ptype, "Active", code, "BLACK", s, f"ZXFW98{pid}{i}", "2990.00", "2990.00",
                              "700.00", i == 0)
            if i == 0:
                r.update({"Vendor": "TEST MAISON", catm.SEASON: "F/W 98", "Tags": "WOMEN, F/W 98"})
            rows.append(r)
    return base._write_catalog(tmp_path / "catalog.csv", rows)


def shoe_exports(tmp_path):
    d = tmp_path / "shoe-exports"
    d.mkdir(exist_ok=True)
    return [write_export(d / "MAIN-SHOES.xlsx", [
        ex_row("99S", MULE, "NOIR TEST", "Test Clogs 98", 523.17, 1487, "WOMAN TEST", "TEST CLOGS", "TEST HEELED CLOGS",
               [("37", 1)]),
        ex_row("99S", SLING, "NOIR TEST", "Test Straps 98", 487.63, 1489, "WOMAN TEST", "TEST STRAPS",
               "TEST STRAPPED SHOES", [("38", 2)])])]


def review_of(review, code, column):
    (v,) = review[(review["Code"] == code) & (review["Column"] == column)].drop_duplicates("Value").itertuples()
    return v


# ---- 1. NEW titles from the order export's Name ---------------------------------------------------------------------
def test_without_an_export_two_shoes_of_one_material_draft_one_title_the_defect(tmp_path):
    _, review, checks = service.draft(pdf(tmp_path, SHOES), catalog(tmp_path), cfg())
    assert set(review[review["Column"] == "Title"]["Value"]) == {"Test Suede in Z11"}
    assert by_check(checks)[TITLE_CHECK]["Result"] == "FAIL"
    assert review_of(review, MULE, "Title").Source == "guess"


def test_an_export_row_names_each_new_title_and_the_title_checks_pass(tmp_path):
    po, review, checks = service.draft(pdf(tmp_path, SHOES), catalog(tmp_path), cfg(),
                                       order_exports=shoe_exports(tmp_path))
    by = by_check(checks)
    assert po is not None and by[TITLE_CHECK]["Result"] == "PASS"
    assert "One manufacture code per NEW title" not in fails(checks)
    assert "NEW title does not collide with a live handle" not in by
    mule, sling = review_of(review, MULE, "Title"), review_of(review, SLING, "Title")
    assert (mule.Value, sling.Value) == ("Test Clogs 98 in Noir Test", "Test Straps 98 in Noir Test")
    assert {mule.Source, sling.Source} == {EXPORT}
    assert mule.Why == "MAIN-SHOES.xlsx row 2 (99S): Name 'Test Clogs 98' in house style, Season 99S"
    assert "TEST SUEDE" not in mule.Why and "Suede" not in mule.Value
    tag = review_of(review, MULE, poxlsx.TITLE_TAG)
    assert (tag.Value, tag.Source) == ("TEST MAISON - Test Clogs 98 in Noir Test |MARAIS", EXPORT)
    rows = po_rows(po)
    assert {r["Title"] for r in rows if r[CODE] == MULE} == {"Test Clogs 98 in Noir Test"}


def test_the_brands_colour_spelling_respells_the_export_colour_in_the_title(tmp_path):
    _, review, _ = service.draft(pdf(tmp_path, SHOES), catalog(tmp_path), cfg(colour_spelling={"NOIR TEST": "Black"}),
                                 order_exports=shoe_exports(tmp_path))
    assert review_of(review, SLING, "Title").Value == "Test Straps 98 in Black"


def test_a_live_product_of_the_same_style_and_fabric_names_it_first_and_another_fabric_never(tmp_path):
    live = ((("73", "Test Heeled Clogs H99 in Rouge", "WOMEN SHOES TEST", "ZZ3M0011C011Z Z12"),
             ("74", "Test Wide Straps in Black", "WOMEN SHOES TEST", "ZZ3G0012C099Z Z11")))
    _, review, checks = service.draft(pdf(tmp_path, SHOES), catalog(tmp_path, live), cfg(),
                                      order_exports=shoe_exports(tmp_path))
    mule, sling = review_of(review, MULE, "Title"), review_of(review, SLING, "Title")
    assert mule.Value == "Test Heeled Clogs H99 in Noir Test"   # amber: its colour words are the export's
    assert mule.Why.startswith("same style+fabric: stem of 'Test Heeled Clogs H99 in Rouge'")
    assert "'Test Clogs 98'" in mule.Why
    assert (sling.Value, sling.Source) == ("Test Straps 98 in Noir Test", EXPORT)
    assert by_check(checks)[TITLE_CHECK]["Result"] == "PASS"


# ---- 2. a NEW line under the store's spelling of a misprinted style -----------------------------------------------
def test_a_misprinted_style_not_yet_live_drafts_new_under_the_stores_code_and_every_check_passes(tmp_path):
    po, review, checks = service.draft(pdf(tmp_path), catalog(tmp_path), cfg(), order_exports=rx.exports(tmp_path))
    by = by_check(checks)
    assert po is not None
    assert by[QTY_CHECK]["Result"] == "PASS" and by[TOTAL_CHECK]["Result"] == "PASS"
    assert by[draftm.SPELLED_CHECK]["Result"] == "INFO"
    assert by[draftm.SPELLED_CHECK]["Detail"].startswith(f"{PANTS} -> {PANTS_LIVE}: no live product has either code")
    assert "Joined by join_key_alt (join_key finds no live product)" not in by
    rows = [r for r in po_rows(po) if r[CODE] in (PANTS, PANTS_LIVE)]
    assert {(r["Command"], r[CODE]) for r in rows} == {("NEW", PANTS_LIVE)}
    assert {r["Option2 Value"]: r["Order Qty"] for r in rows if r["Order Qty"]} == {"36": 1, "38": 2}
    code = review_of(review, PANTS_LIVE, CODE)
    assert code.Source == "rule" and code.Colour == "amber"
    assert code.Why == (f"990000001 line 1 (TEST PANTS DENIM); the OC prints {PANTS}, and no live product has either "
                        "code: the brand's export_styles and join_key_alt '{style_alt} {colour}' give "
                        f"{PANTS_LIVE}, the style as its order exports print it")
    # the order exports still join it by the code the OC prints, and its facts reach the NEW product
    assert by[oe.MATCH_CHECK]["Detail"].startswith("2 of 2 OC codes are in the order exports")
    assert oe.DISAGREE_CHECK not in by and oe.NEAR_CHECK not in by
    title = review_of(review, PANTS_LIVE, "Title")
    assert (title.Value, title.Source) == ("Test Pants in Noir Test", EXPORT)


def test_complete_reconcile_and_a_prior_po_key_the_new_line_by_the_stores_code(tmp_path):
    config, cat = cfg(), catalog(tmp_path)
    po, _, _ = service.draft(pdf(tmp_path), cat, config)
    out = tmp_path / "po.xlsx"
    out.write_bytes(po)
    docs = richemont.parse_checked(pdf(tmp_path))
    done = by_check(complete.run(str(out), docs, config, catm.load(cat), base._hist(), base._tags(),
                                 str(tmp_path / "done.xlsx")))
    assert done[QTY_CHECK]["Result"] == "PASS"
    assert done["Order Qty and Total Order equal the OC"]["Result"] == "PASS"
    assert done["Wholesale equals the OC on every row"]["Result"] == "PASS"
    _, rows = poxlsx.read_po(str(out))
    assert {r[CODE] for r in rows} == {PANTS_LIVE, BIKER}
    res = reconcile.compare(rows, rows, docs, brand=config)
    assert (res["draft_qty_mismatch"], res["hand_qty_mismatch"], res["draft_price_diff"]) == ([], [], [])
    again, _, checks = service.draft(pdf(tmp_path), cat, config, prior_path=str(out))
    assert again is not None
    assert by_check(checks)[cartorder.CHANGES_CHECK]["Result"] == "INFO"
    assert "no quantity, price or code changed" in by_check(checks)[cartorder.CHANGES_CHECK]["Detail"]


@pytest.mark.parametrize("change", [dict(join_key_alt=None), dict(export_styles=None),
                                    dict(join_key_alt="{style_alt}{colour}")],
                         ids=["no join_key_alt", "no export_styles", "join_key_alt not the join_key's shape"])
def test_without_the_stores_spelling_of_the_join_key_the_new_line_keeps_the_printed_code(tmp_path, change):
    po, review, checks = service.draft(pdf(tmp_path), catalog(tmp_path), cfg(**change))
    assert {r[CODE] for r in po_rows(po)} == {PANTS, BIKER}
    assert draftm.SPELLED_CHECK not in by_check(checks) and by_check(checks)[QTY_CHECK]["Result"] == "PASS"
    assert review_of(review, PANTS, CODE).Source == "OC"


def test_a_style_alt_the_line_prints_is_never_respelled_by_export_styles():
    line = dict(line_no=1, style=PRINTED, fabric=None, colour="Z01", sizes={"36": 1})
    docs = [dict(doc="D1", collection=None, lines=[dict(line, style_alt="ZZ9P1Z001Z")])]
    assert oc_lines(docs, cfg())[0]["export_code"] is None
    docs[0]["lines"] = [line]
    assert oc_lines(docs, cfg())[0]["export_code"] == PANTS_LIVE


def test_a_live_misprinted_line_still_merges_and_says_so(tmp_path):
    po, _, checks = service.draft(pdf(tmp_path), rx.catalog(tmp_path), cfg())
    assert by_check(checks)["Joined by join_key_alt (join_key finds no live product)"]["Detail"] == \
        f"{PANTS} -> {PANTS_LIVE}"
    assert draftm.SPELLED_CHECK not in by_check(checks)
    assert {r["Command"] for r in po_rows(po) if r[CODE] == PANTS_LIVE} == {"MERGE"}


# ---- 3. several files of one order as one PO --------------------------------------------------------------------
def two_files(tmp_path, monkeypatch, second=SHOES, doc="990000002", **kw):
    first = pdf(tmp_path)
    monkeypatch.setattr(synth, "DOC", doc)
    d = tmp_path / "second"
    d.mkdir()
    other = synth.richemont_pdf(str(d / "shoes.pdf"), articles=second, **kw)
    monkeypatch.setattr(synth, "DOC", "990000001")
    return [first, other]


def test_two_files_of_one_order_draft_one_po_with_one_sku_sequence_and_one_set_of_checks(tmp_path, monkeypatch):
    files = two_files(tmp_path, monkeypatch)
    po, review, checks = service.draft(files, catalog(tmp_path), cfg(), order_exports=shoe_exports(tmp_path))
    by = by_check(checks)
    assert po is not None and service.blocking(checks) == []
    assert by[service.FILES_CHECK] == dict(
        Check=service.FILES_CHECK, Result="INFO",
        Detail="2 files, 2 confirmations: rich.pdf (990000001); shoes.pdf (990000002). Drafted together: one SKU "
               "sequence and one set of checks")
    assert by["OC totals reproduced (parsed = printed)"]["Detail"].startswith("2 confirmations, 4 lines, 7 units")
    assert by[QTY_CHECK]["Result"] == "PASS" and by[TOTAL_CHECK]["Result"] == "PASS"
    assert by[TITLE_CHECK]["Result"] == "PASS"
    assert [c["Check"] for c in checks].count(service.READER_CHECK) == 1   # a built-in reader's row, once
    new = sorted(r["Variant SKU"] for r in po_rows(po) if r["Command"] == "NEW")
    assert new == [f"ZXSS99{n:03d}" for n in range(1, len(new) + 1)] and len(new) == len(set(new))
    assert {r[CODE] for r in po_rows(po)} == {PANTS_LIVE, BIKER, MULE, SLING}


def test_one_file_in_a_list_drafts_exactly_as_its_path(tmp_path):
    cat = catalog(tmp_path)
    one = service.draft(pdf(tmp_path), cat, cfg(), order_exports=rx.exports(tmp_path))
    listed = service.draft([pdf(tmp_path)], cat, cfg(), order_exports=rx.exports(tmp_path))
    assert one[2] == listed[2] and service.FILES_CHECK not in by_check(one[2])
    pd.testing.assert_frame_equal(one[1], listed[1])
    assert po_rows(one[0]) == po_rows(listed[0])


def test_a_file_that_fails_its_own_gates_stops_the_draft_and_is_named(tmp_path, monkeypatch):
    files = two_files(tmp_path, monkeypatch, total="9 999,99")
    po, _, checks = service.draft(files, catalog(tmp_path), cfg())
    assert po is None
    assert by_check(checks)[service.FILES_CHECK]["Detail"] == (
        "shoes.pdf refused (the checks naming it say why), so nothing was drafted; read: rich.pdf (990000001)")
    gate = [c for c in checks if c["Check"] == service.GATE_CHECK]
    assert gate and all(c["Detail"].startswith("shoes.pdf: ") for c in gate)


def test_a_file_for_another_customer_is_refused_by_its_own_identity_check(tmp_path, monkeypatch):
    files = two_files(tmp_path, monkeypatch, customer="990002")
    po, _, checks = service.draft(files, catalog(tmp_path), cfg())
    assert po is None and set(fails(checks)) == {service.IDENTITY_CHECK, service.FILES_CHECK}
    assert by_check(checks)[service.IDENTITY_CHECK]["Detail"].startswith("shoes.pdf: ")


def test_one_confirmation_in_two_files_is_refused(tmp_path):
    a = pdf(tmp_path)
    b = str(tmp_path / "copy of rich.pdf")
    shutil.copy(a, b)
    po, _, checks = service.draft([a, b], catalog(tmp_path), cfg())
    assert po is None and service.FILES_CHECK in [c["Check"] for c in service.blocking(checks)]
    assert by_check(checks)[service.FILES_CHECK]["Detail"] == (
        "confirmation 990000001 is in rich.pdf and copy of rich.pdf: its units would count twice. Upload each "
        "confirmation once, the latest if it was sent again")


def _fake_reads(monkeypatch, docs_by_name):
    """read_oc replaced: each file's docs by its name, with a built-in reader's INFO row."""
    def read(path, brand_cfg, reader=None, ai_factory=None):
        return docs_by_name[os.path.basename(path)], [service.fixed_reader_row("richemont")], None
    monkeypatch.setattr(service, "read_oc", read)


def _doc(doc, line, **who):
    d = richemont.parse_checked(line)[0]
    return dict(d, doc=doc, **who)


@pytest.mark.parametrize("field,config_key", [("label", "oc_label"), ("customer_number", "oc_customer"),
                                              ("issuer", "oc_supplier")])
def test_two_files_of_another_brand_or_customer_are_refused_where_the_config_does_not_check_it(
        tmp_path, monkeypatch, field, config_key):
    a, b = (_doc("990000001", pdf(tmp_path)), _doc("990000002", pdf(tmp_path)))
    b[field] = "OTHER " + str(a[field] or "X")
    _fake_reads(monkeypatch, {"a.pdf": [a], "b.pdf": [b]})
    po, _, checks = service.draft([str(tmp_path / "a.pdf"), str(tmp_path / "b.pdf")], catalog(tmp_path),
                                  dict(cfg(), **{config_key: None}))   # the reader is faked: no FIXED_NEEDS
    assert po is None
    detail = by_check(checks)[service.FILES_CHECK]["Detail"]
    assert detail.startswith("the files are not one brand's order to one customer: ")
    assert f"OTHER {a[field] or 'X'} on b.pdf" in detail
    # where the config names it, each file is checked against the config instead, and the files are one order
    po, _, checks = service.draft([str(tmp_path / "a.pdf"), str(tmp_path / "b.pdf")], catalog(tmp_path), cfg())
    assert by_check(checks)[service.FILES_CHECK]["Result"] == "INFO"


def test_ai_reads_counts_every_file_read_by_ai():
    sent = [dict(Check=service.READER_CHECK, Result="WARN", Detail=f"read by AI ({n})") for n in "ab"]
    assert service.ai_reads(sent + [dict(sent[0], Result="INFO", Detail="read by the built-in reader for x")]) == 2


# ---- the page: one uploader, every file of the order --------------------------------------------------------------
def test_the_page_sends_every_file_of_the_order_to_one_draft(tmp_path, monkeypatch):
    import test_oc_page as tp
    seen = []

    def fake(oc, cat, cfg_, **kw):
        seen.append([(os.path.basename(p), open(p, "rb").read()) for p in oc])
        return None, pd.DataFrame(), [dict(Check="A gate", Result="FAIL", Detail="x"),
                                      dict(Check=service.READER_CHECK, Result="WARN", Detail="read by AI (1)"),
                                      dict(Check=service.READER_CHECK, Result="WARN", Detail="read by AI (2)")]
    monkeypatch.setattr(service, "draft", fake)
    at = tp._page_with_brand(tmp_path, monkeypatch, "adapter: otb\noc_label: MM\noc_supplier: X Ltd\n")
    at.file_uploader(key="w_catalog").set_value(tp.CATALOG)
    at.file_uploader(key="w_oc").set_value([("rtw.pdf", b"%PDF-1.4 a", "application/pdf"),
                                            ("shoes.pdf", b"%PDF-1.4 b", "application/pdf")])
    at.run()
    tp.pick_season(at)
    (build,) = [b for b in at.button if b.label == "Build draft PO"]
    build.click().run()
    assert not at.exception
    assert seen == [[("rtw.pdf", b"%PDF-1.4 a"), ("shoes.pdf", b"%PDF-1.4 b")]]
    assert at.session_state["draft"]["made_from"].startswith("rtw.pdf, shoes.pdf and catalog.csv")
    assert at.session_state["draft"]["oc_pdf"] is None   # no one PDF to send for an explanation
    assert at.session_state["ai_reads"] == 2


def test_the_page_sends_one_file_as_before(tmp_path, monkeypatch):
    import test_oc_page as tp
    seen = []
    monkeypatch.setattr(service, "draft", lambda oc, cat, cfg_, **kw: seen.append(
        [(os.path.basename(p), open(p, "rb").read()) for p in oc]) or (None, pd.DataFrame(), [
            dict(Check="A gate", Result="FAIL", Detail="x")]))
    at = tp._page_with_brand(tmp_path, monkeypatch, "adapter: otb\noc_label: MM\noc_supplier: X Ltd\n")
    at.file_uploader(key="w_catalog").set_value(tp.CATALOG)
    at.file_uploader(key="w_oc").set_value(("order.pdf", b"%PDF-1.4", "application/pdf"))
    at.run()
    tp.pick_season(at)
    (build,) = [b for b in at.button if b.label == "Build draft PO"]
    build.click().run()
    assert not at.exception and seen == [[("oc.pdf", b"%PDF-1.4")]]
    assert at.session_state["draft"]["oc_pdf"] == b"%PDF-1.4"
    assert at.session_state["draft"]["made_from"].startswith("order.pdf and catalog.csv")


# ---- the guards each fix adds, one test each ----------------------------------------------------------------------
def _cart_row(code, name, **kw):
    return dict(code=code, row=7, style_name=name, model=code.split(" ")[0], fabric="", colour_code="", colour="",
                gender=None, materials="", made_in="", made_in_raw="", subcategory="", available_sizes=[], **kw)


def test_a_carts_style_name_titles_a_new_product_only_when_it_is_the_product_class(tmp_path):
    from oc.resolve import Resolver
    R = Resolver(cfg(), catm.load(catalog(tmp_path)), base._hist(), base._tags(), [],
                 cart=dict(rows={MULE: _cart_row(MULE, "TEST STYLE NAME")}, label="cart.xlsx"))
    title, source, _ = R.title(MULE, "TEST SUEDE", "Black")
    assert (title, source) == ("Test Suede in Black", "guess")
    assert R.title(MULE, "TEST STYLE NAME", "Black")[:2] == ("Test Style Name in Black", "cart")


def test_an_export_row_with_no_name_leaves_the_title_to_what_comes_next(tmp_path):
    d = tmp_path / "blank"
    d.mkdir()
    ex = [write_export(d / "MAIN-SHOES.xlsx", [
        ex_row("99S", MULE, "NOIR TEST", "", 523.17, 1487, "WOMAN TEST", "TEST CLOGS", "TEST HEELED CLOGS", [("37", 1)]),
        ex_row("99S", SLING, "NOIR TEST", "Test Straps 98", 487.63, 1489, "WOMAN TEST", "TEST STRAPS",
               "TEST STRAPPED SHOES", [("38", 2)])])]
    _, review, _ = service.draft(pdf(tmp_path, SHOES), catalog(tmp_path), cfg(), order_exports=ex)
    assert review_of(review, MULE, "Title").Value == "Test Suede in Noir Test"
    assert review_of(review, SLING, "Title").Value == "Test Straps 98 in Noir Test"


def test_only_a_new_line_finds_its_row_by_the_code_the_oc_prints(tmp_path):
    from oc.resolve import Resolver
    line = dict(code=PANTS_LIVE, printed_code=PANTS)
    printed, own = _cart_row(PANTS, "BY THE PRINT"), _cart_row(PANTS_LIVE, "BY THE STORE CODE")
    hist, tags = base._hist(), base._tags()
    new = Resolver(cfg(), catm.load(catalog(tmp_path)), hist, tags, [line], cart=dict(rows={PANTS: printed}))
    assert new.cart_row(PANTS_LIVE) is printed
    both = Resolver(cfg(), catm.load(catalog(tmp_path)), hist, tags, [line],
                    cart=dict(rows={PANTS: printed, PANTS_LIVE: own}))
    assert both.cart_row(PANTS_LIVE) is own
    merged = Resolver(cfg(), catm.load(rx.catalog(tmp_path)), hist, tags, [line], cart=dict(rows={PANTS: printed}))
    assert merged.cart_row(PANTS_LIVE) is None   # a MERGE row's facts are the live product's, as before


def test_each_ai_read_of_several_files_keeps_its_own_row(tmp_path, monkeypatch):
    a, b = _doc("990000001", pdf(tmp_path)), _doc("990000002", pdf(tmp_path))
    row = dict(Check=service.READER_CHECK, Result="WARN", Detail="read by AI (model x, 9 s, $0.01)")
    monkeypatch.setattr(service, "read_oc", lambda path, *a_, **k: (
        {"a.pdf": [a], "b.pdf": [b]}[os.path.basename(path)], [dict(row)], None))
    _, _, checks = service.draft([str(tmp_path / "a.pdf"), str(tmp_path / "b.pdf")], catalog(tmp_path), cfg())
    assert service.ai_reads(checks) == 2


def test_two_files_that_print_one_label_two_ways_are_one_order(tmp_path, monkeypatch):
    a, b = _doc("990000001", pdf(tmp_path)), _doc("990000002", pdf(tmp_path))
    b["label"] = a["label"].lower().replace(" ", ". ")
    _fake_reads(monkeypatch, {"a.pdf": [a], "b.pdf": [b]})
    _, _, checks = service.draft([str(tmp_path / "a.pdf"), str(tmp_path / "b.pdf")], catalog(tmp_path),
                                 dict(cfg(), oc_label=None))
    assert by_check(checks)[service.FILES_CHECK]["Result"] == "INFO"


def test_a_config_on_hold_reads_none_of_the_files(tmp_path, monkeypatch):
    from oc import brand as brandm
    monkeypatch.setattr(service, "read_oc", lambda *a, **k: pytest.fail("a held config read a file"))
    _, _, checks = service.draft([pdf(tmp_path), pdf(tmp_path)], catalog(tmp_path), cfg(hold="codes do not join"))
    assert [c["Check"] for c in checks].count(brandm.HOLD_CHECK) == 1 and service.FILES_CHECK not in by_check(checks)
