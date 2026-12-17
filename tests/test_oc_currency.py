"""Five readers, one currency rule, and brand templates filled by substitution. Synthetic data only."""
import copy
import csv
import importlib
import io
import types

import openpyxl
import pytest

import oc_synth
import test_oc_tool as base
import thug_synth
from oc import brand as brandm, cli, complete, finalize, poxlsx, service
from oc.adapters import otb
from oc.resolve import Resolver
from oc.util import fmt_eur, fmt_money, iso_currency
from test_oc_ai import PDF_LINES, make_pdf
from test_oc_sportlux import ss26_pdf

USD = dict(base.BRAND, vendor="EXAMPLE USD BRAND", sku_prefix={"S/S": "EXUS"}, cost_currency="USD", _name="ex", _path="t")
FIXED = {"admilano": oc_synth.admilano_pdf, "adidas": oc_synth.adidas_pdf, "fog": oc_synth.fog_pdf,
         "thugclub": thug_synth.portrait_pdf, "sportlux": ss26_pdf}
LAYOUT_WORDS = {"otb": "Maison Margiela, MM6", "admilano": "AD Milano", "adidas": "adidas AG", "fog": "Fear of God",
                "thugclub": "THUG CLUB Corp.", "joor": "JOOR order print",
                "sportlux": "Sportlux"}


def _catalog(tmp_path, vendor="MAISON MARGIELA"):
    rows = [base._variant("1", "Replica Sneaker in White", "MEN SHOES SNEAKERS", "Active", "S99WS0001P0001 101",
                          "WHITE", s, f"ZXFW26{100 + i}", "800.00", "800.00", "310.00", i == 0, vendor=vendor)
            for i, s in enumerate(["40", "41", "42"])]
    return base._write_catalog(tmp_path / "catalog.csv", rows, base.CAT_COLS)


def _stub(monkeypatch, docs):
    monkeypatch.setattr(service, "adapter", lambda cfg: types.SimpleNamespace(parse_checked=lambda p: docs))


def _usd_docs(currency="US Dollar"):
    docs = base._docs()
    docs[0]["currency"] = currency
    return docs


# ---- five readers ---------------------------------------------------------------------
@pytest.mark.parametrize("name", brandm.ADAPTERS)
def test_every_reader_loads_and_the_service_knows_it(name):
    extra = dict(ai=dict(oc_supplier="X Ltd", join_key="{style}"), fog=dict(oc_supplier="X Ltd"),
                 adidas=dict(oc_label="Y-3"), thugclub=dict(oc_label="THUG CLUB"), joor=dict(oc_supplier="x.test"),
                 p3m=dict(oc_supplier="X Ltd"), sportlux=dict(oc_supplier="X Ltd"),
                 stoneisland=dict(oc_label="X LABEL"),
                 richemont=dict(oc_supplier="x.test", oc_label="X SAS", oc_customer="990001"),
                 sheet=dict(join_key="{style} {colour}", sheet=dict(
                     currency="EUR", columns=dict(style="Style", colour_code="Colour", size="Size", qty="Qty",
                                                  price="Price", label="Label")))).get(name, {})
    cfg = brandm.from_mapping(dict(base.BRAND, adapter=name, **extra), "t")
    assert cfg["adapter"] == name
    assert service.adapter(cfg) is importlib.import_module(f"oc.adapters.{name}")
    assert brandm.ADAPTERS == ("otb", "admilano", "adidas", "fog", "thugclub", "joor", "p3m", "sportlux", "stoneisland",
                               "richemont", "sheet", "ai")


def test_an_unknown_reader_is_refused_by_the_service_too():
    with pytest.raises(brandm.BrandError, match="unknown adapter 'pdfminer'"):
        service.adapter({"adapter": "pdfminer"})


@pytest.mark.parametrize("name", list(LAYOUT_WORDS))
def test_a_fixed_reader_on_a_layout_it_does_not_know_says_no_ai_and_points_at_the_ai_box(tmp_path, name):
    pdf = make_pdf(tmp_path / "other.pdf", PDF_LINES)
    docs, checks, info = service.read_oc(pdf, dict(base.BRAND, adapter=name))
    assert docs is None and info is None
    row = checks[0]
    assert row["Check"] == service.READER_CHECK and row["Result"] == "INFO"
    assert LAYOUT_WORDS[name] in row["Detail"] and "no AI was used" in row["Detail"]
    assert [c["Detail"] for c in checks if c["Result"] == "FAIL"] == ["no order confirmations found. " + service.AI_HINT]


@pytest.mark.parametrize("name", list(FIXED))
def test_the_cli_reads_each_fixed_layout_through_the_service(tmp_path, capsys, name):
    pdf = FIXED[name](str(tmp_path / f"{name}.pdf"))
    cfg = tmp_path / f"{name}.yaml"
    cur = "EUR" if name in ("admilano", "sportlux") else "USD"
    who = dict(adidas="oc_label: Y-3\n", fog="oc_supplier: TEST Essentials\n", thugclub="oc_label: THUG CLUB\n",
               sportlux="oc_supplier: TEST General Trading FZCO\n").get(name, "")
    cfg.write_text(f"vendor: X\nadapter: {name}\nsku_prefix: {{S/S: XS}}\ncost_multiplier: 1.5\n"
                   f"cost_currency: {cur}\nmargin_floor: 2.5\n{who}")
    assert cli.main(["read", pdf, "--brand-config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert f"[INFO] Order confirmation reader: read by the built-in reader for" in out and LAYOUT_WORDS[name] in out


# ---- currency -------------------------------------------------------------------------------
@pytest.mark.parametrize("text,code", [("European Euro", "EUR"), ("Euro", "EUR"), ("EUR", "EUR"), (" eur ", "EUR"),
                                       ("€", "EUR"), ("US Dollar", "USD"), ("USD", "USD"), ("US$", "USD"),
                                       ("$", None), ("Swiss Franc", None), ("", None), (None, None)])
def test_printed_currency_text_is_normalised(text, code):
    assert iso_currency(text) == code


def test_cost_price_text_carries_the_currency():
    assert fmt_money(150, "USD") == "USD 150" and fmt_money(150.5, "USD") == "USD 150.50"
    assert fmt_eur(34) == "EUR 34" and fmt_eur(34.25) == "EUR 34.25"


@pytest.mark.parametrize("currency,brand_cur,ok", [
    ("European Euro", "EUR", True), ("EUR", "eur", True), ("US Dollar", "USD", True), ("USD", "EUR", False),
    ("European Euro", "USD", False), (None, "EUR", False), ("Swiss Franc", "EUR", False)])
def test_every_fixed_reader_refuses_an_oc_in_another_currency(monkeypatch, currency, brand_cur, ok):
    docs = _usd_docs(currency)
    _stub(monkeypatch, docs)
    got, checks, _ = service.read_oc("oc.pdf", dict(base.BRAND, cost_currency=brand_cur))
    if ok:
        assert got is docs and not service.fails(checks)
        return
    (f,) = service.fails(checks)
    assert got is None and f["Check"] == service.CURRENCY_CHECK
    assert f"SS - 1 is in {currency or 'no currency the reader could find'}" in f["Detail"]
    assert f"the brand's cost currency is {brand_cur.upper()}" in f["Detail"]


def test_a_real_usd_layout_is_refused_for_a_eur_brand(tmp_path):
    pdf = oc_synth.fog_pdf(str(tmp_path / "fog.pdf"))
    fog_cfg = dict(base.BRAND, adapter="fog", oc_supplier=["TEST Essentials"], oc_label=None)
    docs, checks, _ = service.read_oc(pdf, dict(fog_cfg, cost_currency="EUR"))
    assert docs is None and [c["Check"] for c in service.fails(checks)] == [service.CURRENCY_CHECK]
    docs, checks, _ = service.read_oc(pdf, dict(fog_cfg, cost_currency="USD"))
    assert docs and not service.fails(checks)


def test_a_usd_draft_writes_and_words_every_amount_in_usd(tmp_path, monkeypatch):
    _stub(monkeypatch, _usd_docs())
    po, review, checks = service.draft("oc.pdf", _catalog(tmp_path, USD["vendor"]), USD)
    assert po is not None
    cp = review[review["Column"] == poxlsx.COST_PRICE]
    assert set(cp["Value"]) == {"USD 200"}
    cost_why = set(review[review["Column"] == "Variant Cost"]["Why"])
    assert cost_why == {"USD 200 x 1.5 (season cost convention)"}
    by = {c["Check"]: c["Detail"] for c in checks}
    assert "6 units, USD 1,200.00 (printed 6 / USD 1,200.00)" in by["OC totals reproduced (parsed = printed)"]
    assert by["PO Order Qty and Total Order equal the OC"] == "6 units, USD 1,200.00"
    blob = review.to_csv() + str(checks)
    assert "EUR" not in blob
    ws = openpyxl.load_workbook(io.BytesIO(po))["Sheet1"]
    for col in ("Wholesale Price", "Total Order"):
        fmt = ws.cell(2, poxlsx.PO_HEADER.index(col) + 1).number_format
        assert '"USD "' in fmt and "€" not in fmt
    assert openpyxl.load_workbook(io.BytesIO(po))["Sheet1"].cell(
        2, poxlsx.PO_HEADER.index(poxlsx.COST_PRICE) + 1).value == "USD 200"


def test_a_eur_draft_keeps_the_euro_format():
    assert poxlsx.money_format("EUR") == poxlsx.EUR_FMT


def test_complete_checks_and_writes_cost_price_in_the_brand_currency(tmp_path):
    cat = base.catm.load(_catalog(tmp_path))
    row = {"Command": "MERGE", "Title": "Replica Sneaker in White", "Vendor": "EXAMPLE USD BRAND",
           "Type": "MEN SHOES SNEAKERS", "Option2 Value": "41", "Variant SKU": "ZXFW26101", "Variant Price": 800.0,
           poxlsx.CODE: "S99WS0001P0001 101", "Order Qty": 1, "Wholesale Price": 200.0, "Total Order": 200.0,
           "Variant Cost": 300.0, poxlsx.MADE_IN: "Italy"}

    def run(cost_price, **kw):
        hand = tmp_path / "hand.xlsx"
        base._hand_po(hand, [dict(row, **{poxlsx.COST_PRICE: cost_price})])
        out = tmp_path / "po.xlsx"
        checks = complete.run(str(hand), _usd_docs(), USD, cat, base._hist(), base._tags(), str(out), **kw)
        return {c["Check"]: c for c in checks}, out
    ok, _ = run("USD 200")
    assert ok["cost_price metafield = 'USD <wholesale>' on every row"]["Result"] == "PASS"
    assert "USD" in ok["Order Qty and Total Order equal the OC"]["Detail"]
    bad, _ = run("EUR 200")
    assert bad["cost_price metafield = 'USD <wholesale>' on every row"]["Result"] == "FAIL"
    _, out = run("USD 150", price_overrides={"S99WS0001P0001 101": 200.0})
    ws = openpyxl.load_workbook(out).worksheets[0]
    assert ws.cell(2, poxlsx.PO_HEADER.index(poxlsx.COST_PRICE) + 1).value == "USD 200"


def test_finalize_words_and_formats_the_delivery_file_in_the_brand_currency(tmp_path):
    po = base._finalize_po(tmp_path)
    cat = base.catm.load(_catalog(tmp_path))
    prefix = str(tmp_path / "x-")
    checks = finalize.run(po, dict(USD, vendor="MAISON MARGIELA"), cat, prefix)
    note = next(c["Detail"] for c in checks if "Delivery.xlsx" in str(c["Detail"]))
    assert " USD " in note and "EUR" not in note
    ws = openpyxl.load_workbook(prefix + "Delivery.xlsx")["Sheet 1"]
    hdr = [c.value for c in ws[1]]
    assert '"USD "' in ws.cell(2, hdr.index("Wholesale Price") + 1).number_format


def test_the_gates_word_money_in_the_documents_currency():
    d = _usd_docs()
    d[0]["net"] = 1201.0
    tail = f". {otb.NOT_ADDING_UP}"
    assert otb.gate_problems(d) == ["SS - 1: its lines add up to USD 1,200.00, but it prints a net total of USD 1,201.00" + tail]
    d[0]["currency"] = None
    assert otb.gate_problems(d) == ["SS - 1: its lines add up to 1,200.00, but it prints a net total of 1,201.00" + tail]
    d[0]["currency"] = "European Euro"
    assert otb.gate_problems(d) == ["SS - 1: its lines add up to EUR 1,200.00, but it prints a net total of EUR 1,201.00" + tail]


# ---- title_tag and body_html ------------------------------------------------------------------
@pytest.mark.parametrize("key,tpl", [
    ("title_tag", "{vendor:>999999999} - {title}"), ("title_tag", "{vendor} - {title!r}"),
    ("title_tag", "{vendor.upper} - {title}"), ("title_tag", "{vendor} - {title[0]}"),
    ("title_tag", "{{vendor}} - {title}"), ("title_tag", "{vendor} - {titel}"), ("title_tag", "{vendor} - {}"),
    ("body_html", "<p>{composition:>99999999}</p>"), ("body_html", "<p>{code!s}</p>"),
    ("body_html", "<p>{made_in.__class__}</p>"), ("body_html", "<p>{title}</p>"), ("body_html", "<p>{code</p>"),
])
def test_a_text_template_with_any_other_brace_is_refused_at_load(key, tpl):
    with pytest.raises(brandm.BrandError) as e:
        brandm.from_mapping(dict(base.BRAND, **{key: tpl}), "uploaded file x.yaml")
    assert f"{key} {tpl!r} may use only" in str(e.value)
    assert "no format specs, conversions or other braces" in str(e.value)


def test_the_default_and_plain_templates_load():
    cfg = brandm.from_mapping(dict(base.BRAND), "t")
    assert cfg["title_tag"] == brandm.DEFAULTS["title_tag"] and cfg["body_html"] == brandm.DEFAULTS["body_html"]
    brandm.from_mapping(dict(base.BRAND, title_tag="{title} | {vendor}", body_html="<p>{code}</p>"), "t")


def test_text_templates_are_filled_by_substitution_never_by_format():
    """Even a template that skipped the load check is copied literally, never interpreted."""
    b = dict(base.BRAND, title_tag="{vendor:>30}|{title}|{vendor}", body_html="{code!r}|{composition}|{made_in}")
    R = Resolver(b, types.SimpleNamespace(handles=set()), base._hist(), [])
    assert R.title_tag("Tee") == "{vendor:>30}|Tee|MAISON MARGIELA"
    assert R.body_html("A<1", "Cotton & Silk", "Italy") == "{code!r}|Cotton &amp; Silk|Italy"


def test_the_default_templates_fill_as_before():
    assert all(base.BRAND[k] == brandm.DEFAULTS[k] for k in brandm.TEXT_TEMPLATES)
    R = Resolver(dict(base.BRAND), types.SimpleNamespace(handles=set()), base._hist(), [])
    assert R.title_tag("Replica Sneaker in White") == "MAISON MARGIELA - Replica Sneaker in White |MARAIS"
    assert R.body_html("S99 1", "100% Calf", "Italy") == \
        "<p>Composition: 100% Calf</p> <p>Made in Italy</p> <p>SKU: S99 1</p>"


# ---- the PO's money against an OC priced in fractions of a cent ----------------------------------------------
def _fraction_docs():
    docs = _usd_docs()
    a, b = docs[0]["lines"]
    docs[0].update(total_qty=6, net=396.0306, lines=[
        dict(a, sizes={"40": 1, "41": 1, "42": 1}, qty=3, price=66.0051, line_value=198.0153),
        dict(b, sizes={"41": 1, "42": 1, "43": 1}, qty=3, price=66.0051, line_value=198.0153)])
    return docs


def test_a_wholesale_in_fractions_of_a_cent_drafts_although_each_row_rounds_to_the_cent(tmp_path, monkeypatch):
    _stub(monkeypatch, _fraction_docs())   # six rows of 66.01 = 396.06 against the OC's 396.03
    po, _, checks = service.draft("oc.pdf", _catalog(tmp_path, USD["vendor"]), USD)
    by = {c["Check"]: c for c in checks}
    assert by["PO Order Qty and Total Order equal the OC"] == dict(
        Check="PO Order Qty and Total Order equal the OC", Result="PASS",
        Detail="6 units, USD 396.03 (the Total Order column, each row rounded to the cent, sums to USD 396.06)")
    assert po is not None


@pytest.mark.parametrize("value, ok", [(200.0, True), (200.009, True), (199.991, True), (200.011, False),
                                       (198.5, False)])
def test_po_money_matches_the_oc_within_a_cent_in_its_own_unit(value, ok):
    from oc import draft
    assert draft.money_matches(value, 200.0) is ok


def test_a_live_variant_whose_sku_carries_the_season_prefix_is_not_a_new_sku(tmp_path, monkeypatch):
    _stub(monkeypatch, _usd_docs())
    _, _, checks = service.draft("oc.pdf", _catalog(tmp_path, USD["vendor"]),
                                 dict(USD, sku_prefix={"F/W": "ZXFW"}, season="F/W 26"))
    (c,) = [c for c in checks if c["Check"].startswith("SKUs unique in the sheet")]
    assert (c["Result"], c["Detail"]) == ("PASS", "4 new SKUs (ZXFW26103..ZXFW26106); 0 duplicated"), c


def test_complete_accepts_a_hand_po_whose_rows_round_an_oc_priced_in_fractions_of_a_cent(tmp_path):
    sizes = ["40", "41", "42", "43", "44", "45"]
    cat = base.catm.load(base._write_catalog(tmp_path / "catalog.csv", [
        base._variant("1", "Replica Sneaker in White", "MEN SHOES SNEAKERS", "Active", "S99WS0001P0001 101", "WHITE", s,
                      f"ZXFW26{100 + i}", "800.00", "800.00", "310.00", i == 0) for i, s in enumerate(sizes)], base.CAT_COLS))
    docs = _usd_docs()
    docs[0].update(total_qty=6, net=396.0306, lines=[dict(docs[0]["lines"][0], sizes=dict.fromkeys(sizes, 1), qty=6,
                                                          price=66.0051, line_value=396.0306)])
    rows = [{"Command": "MERGE", "Title": "Replica Sneaker in White", "Vendor": "EXAMPLE USD BRAND",
             "Type": "MEN SHOES SNEAKERS", "Option2 Value": s, "Variant SKU": f"ZXFW26{100 + i}", "Variant Price": 800.0,
             poxlsx.CODE: "S99WS0001P0001 101", "Order Qty": 1, "Wholesale Price": 66.0051, "Total Order": 66.01,
             "Variant Cost": 300.0, poxlsx.MADE_IN: "Italy", poxlsx.COST_PRICE: "USD 66.0051"} for i, s in enumerate(sizes)]
    hand = tmp_path / "hand.xlsx"
    base._hand_po(hand, rows)
    checks = complete.run(str(hand), docs, USD, cat, base._hist(), base._tags(), str(tmp_path / "po.xlsx"))
    (c,) = [c for c in checks if c["Check"] == "Order Qty and Total Order equal the OC"]
    assert (c["Result"], c["Detail"]) == (
        "PASS", "6 units, USD 396.03 at the OC's prices (OC 6, USD 396.03); the Total Order column sums to USD 396.06")


@pytest.mark.parametrize("qtys, result", [((3, 3), "PASS"), ((3, 4), "FAIL")])
def test_complete_checks_a_hand_po_of_several_units_a_row_at_cent_rounded_prices(tmp_path, qtys, result):
    cat = base.catm.load(_catalog(tmp_path))
    docs = _usd_docs()
    docs[0].update(total_qty=6, net=396.0306, lines=[dict(docs[0]["lines"][0], sizes={"40": 3, "41": 3}, qty=6,
                                                          price=66.0051, line_value=396.0306)])
    rows = [{"Command": "MERGE", "Title": "Replica Sneaker in White", "Vendor": "EXAMPLE USD BRAND",
             "Type": "MEN SHOES SNEAKERS", "Option2 Value": s, "Variant SKU": f"ZXFW26{100 + i}", "Variant Price": 800.0,
             poxlsx.CODE: "S99WS0001P0001 101", "Order Qty": q, "Wholesale Price": 66.01, "Total Order": round(q * 66.01, 2),
             "Variant Cost": 99.02, poxlsx.MADE_IN: "Italy", poxlsx.COST_PRICE: "USD 66.01"}
            for i, (s, q) in enumerate(zip(["40", "41"], qtys))]
    hand = tmp_path / "hand.xlsx"
    base._hand_po(hand, rows)
    checks = complete.run(str(hand), docs, USD, cat, base._hist(), base._tags(), str(tmp_path / "po.xlsx"))
    (c,) = [c for c in checks if c["Check"] == "Order Qty and Total Order equal the OC"]
    assert c["Result"] == result, c


# ---- a new size on a live product in another size system ------------------------------------------------------
@pytest.mark.parametrize("size, system", [("XS", "alpha"), ("XS - S", "alpha"), ("2XS", "alpha"), ("3XL", "alpha"),
                                          ("38", "number"), ("6.5", "number"), (40.0, "number"), ("90CM", "length"),
                                          ("OS", "one"), ("UNI", "one"), ("TALL XXL", None), ("38/40", None)])
def test_a_size_belongs_to_one_size_system(size, system):
    from oc.util import size_system
    assert size_system(size) == system


@pytest.mark.parametrize("new, warned", [("S", True), ("43", False), ("TALL XXL", False)])
def test_a_new_size_outside_a_live_product_s_size_system_is_amber_and_warned(tmp_path, monkeypatch, new, warned):
    from oc.resolve import OFF_RUN
    docs = _usd_docs()
    docs[0].update(total_qty=2, net=400.0, lines=[dict(docs[0]["lines"][0], sizes={"41": 1, new: 1}, qty=2,
                                                      line_value=400.0)])
    _stub(monkeypatch, docs)
    po, review, checks = service.draft("oc.pdf", _catalog(tmp_path, USD["vendor"]), USD)
    warn = [c for c in checks if c["Check"] == "New sizes on live products stay in their size run"]
    cell = review[(review["Column"] == "Option2 Value") & (review["Value"] == new)]
    if warned:
        assert warn == [dict(Check="New sizes on live products stay in their size run", Result="WARN",
                             Detail="S99WS0001P0001 101 S on Replica Sneaker in White (live 40, 41, 42)")]
        assert list(cell["Source"]) == [OFF_RUN]
        ws = openpyxl.load_workbook(io.BytesIO(po))["Sheet1"]
        r = next(i for i in range(2, ws.max_row + 1) if ws.cell(i, poxlsx.PO_HEADER.index("Option2 Value") + 1).value == new)
        assert ws.cell(r, poxlsx.PO_HEADER.index("Option2 Value") + 1).fill.fgColor.rgb.endswith("FFEB9C")
    else:   # 43 is a size no live product of the brand carries, TALL XXL is in no size system: amber, not off-run
        from oc.resolve import UNKNOWN_SIZE
        assert warn == [] and list(cell["Source"]) == [UNKNOWN_SIZE]


# ---- two orders of one product ----------------------------------------------------------------------------------
def _two_orders(price_b):
    a, b = _usd_docs()[0], _usd_docs()[0]
    line = a["lines"][0]
    a.update(doc="ORD-A", total_qty=1, net=200.0, lines=[dict(line, sizes={"41": 1}, qty=1, line_value=200.0)])
    b.update(doc="ORD-B", total_qty=3, net=3 * price_b,
             lines=[dict(line, line_no=7, sizes={"41": 2, "42": 1}, qty=3, price=price_b, line_value=3 * price_b)])
    return [a, b]


def test_two_orders_of_one_code_at_one_price_draft_as_one_product(tmp_path, monkeypatch):
    _stub(monkeypatch, _two_orders(200.0))
    po, review, checks = service.draft("oc.pdf", _catalog(tmp_path, USD["vendor"]), USD)
    by = {c["Check"]: c for c in checks}
    assert by["One product per code: lines of one code at one price merged"]["Detail"] == \
        "S99WS0001P0001 101: ORD-A line 1 + ORD-B line 7"
    assert by["SKUs unique in the sheet (new ones skip the catalog's; finalize checks them against the store again)"][
        "Result"] == "PASS" and "Each join key on one OC line" not in by
    qty = review[review["Column"] == "Order Qty"]
    assert dict(zip(qty["Size"], qty["Value"])) == {"40": 0, "41": 3, "42": 1}
    assert po is not None


def test_two_orders_of_one_code_at_two_prices_stay_apart_and_refuse(tmp_path, monkeypatch):
    _stub(monkeypatch, _two_orders(210.0))
    po, _, checks = service.draft("oc.pdf", _catalog(tmp_path, USD["vendor"]), USD)
    by = {c["Check"]: c for c in checks}
    assert by["Each join key on one OC line"]["Result"] == "WARN"
    assert by["SKUs unique in the sheet (new ones skip the catalog's; finalize checks them against the store again)"][
        "Result"] == "FAIL" and po is None


def test_a_men_s_and_a_women_s_order_of_one_code_stay_apart(tmp_path, monkeypatch):
    docs = _two_orders(200.0)
    docs[1]["gender"] = "WOMEN"
    _stub(monkeypatch, docs)
    po, _, checks = service.draft("oc.pdf", _catalog(tmp_path, USD["vendor"]), USD)
    by = {c["Check"]: c for c in checks}
    assert "One product per code: lines of one code at one price merged" not in by
    assert by["Each join key on one OC line"]["Result"] == "WARN" and po is None
