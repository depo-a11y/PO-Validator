"""The Sportswear Company (Stone Island) order-confirmation reader, on synthetic PDFs (tests/si_synth.py) only:
order data is never committed to this public repo."""
import pytest

import si_synth as S
import test_oc_tool as base
from oc import brand as brandm, draft, service
from oc.adapters import otb, stoneisland as si
from oc.brand import code_for

BRAND = dict(base.BRAND, adapter="stoneisland", vendor="EXAMPLE ISLAND", oc_supplier=["SPORTSWEAR COMPANY S.P.A."],
             oc_label=["STONE ISLAND"], join_key="{style}{fabric} {colour}",
             join_key_alt="{style_alt}{fabric} {colour}", _name="ex")


@pytest.fixture(scope="module")
def good(tmp_path_factory):
    return S.si_pdf(str(tmp_path_factory.mktemp("si") / "si.pdf"))


@pytest.fixture
def pdf(tmp_path):
    def make(**kw):
        return S.si_pdf(str(tmp_path / "si-fault.pdf"), **kw)
    return make


def lines(docs):
    return {l["line_no"]: l for d in docs for l in d["lines"]}


def problems(path):
    return si.parse(path)[1]


def test_reads_every_line_and_reproduces_the_printed_totals(good):
    docs = si.parse_checked(good)
    t = si.totals(docs)
    assert (t["docs"], t["lines"], t["units"], t["value"]) == (1, 5, 17, 6490.0)
    assert (t["printed_units"], t["printed_value"]) == (17, 6490.0)
    assert otb.gate_problems(docs) == []


def test_quantities_go_to_the_size_above_them_not_to_the_first_sizes(good):
    ls = lines(si.parse_checked(good))
    assert ls[1]["sizes"] == {"M": 2, "L": 2, "XL": 1, "XXL": 1}
    assert ls[2]["sizes"] == {"XS": 1, "S": 2, "M": 1}
    assert ls[3]["sizes"] == {"30": 1, "32": 2}
    assert ls[4]["sizes"] == {"UN": 3}


def test_a_size_run_that_starts_later_is_read_against_its_own_header(good):
    l = lines(si.parse_checked(good))[5]
    assert l["size_run"] == ["S", "M", "L", "XL", "XXL", "3X"]
    assert l["sizes"] == {"L": 1}   # the third cell of this line's run, which is M on a run from XS


def test_line_fields_and_both_manufacture_code_forms(good):
    l = lines(si.parse_checked(good))[1]
    assert (l["model"], l["style"], l["style_alt"], l["fabric"], l["colour"]) == \
        ("ZZS99Z900001", "Z900001", "ZZS99Z900001", "ZP001", "ZC001")
    assert (l["qty"], l["price"], l["line_value"], l["product_class"], l["um"]) == (6, 100.0, 600.0, "SHIRTS", "NR")
    assert code_for(BRAND, l["style"], l["fabric"], l["colour"]) == "Z900001ZP001 ZC001"
    assert code_for(BRAND, l["style"], l["fabric"], l["colour"], BRAND["join_key_alt"], l["style_alt"]) == \
        "ZZS99Z900001ZP001 ZC001"
    assert lines(si.parse_checked(good))[2]["price"] == 1250.0   # thousands dot, decimal comma


def test_document_fields(good):
    (d,) = si.parse_checked(good)
    assert (d["doc"], d["date"], d["currency"], d["issuer"], d["label"], d["season"], d["proposal"]) == \
        ("99999/SI/0001", "01/03/2099", "EUR", "SPORTSWEAR COMPANY S.P.A.", "STONE ISLAND", "S/S 99", "900001")
    assert d["pages"] == [2, 3]   # the notes page and the terms page are not order pages
    assert draft.printed_by(d, BRAND) == "S/S 99"


@pytest.mark.parametrize("fault,want", [
    (dict(shift=(1, 9.0)), "pt from size column"),
    (dict(qty=(1, "7")), "sizes sum 6 != Tot. Qty 7"),
    (dict(amount=(2, "5.100,00")), "4 x 1250.0 = 5000.00 != line value 5100.0"),
    (dict(discount=(2, "10,00")), "a discount '10,00' is printed"),
    (dict(giveaways="50,00"), "Giveaways 50,00 printed"),
    (dict(total="6.500,00"), "Total 6,500.00 is not the Taxable 6,490.00"),
    (dict(drop_page=1), "line 4 follows line 0"),
    (dict(drop_page=1), "order page(s) [1] of 3 are not in this file"),
    (dict(number_from=2), "line 2 follows line 0"),
])
def test_faults_hold_the_confirmation(pdf, fault, want):
    probs = problems(pdf(**fault))
    assert any(want in p for p in probs), probs
    with pytest.raises(otb.GateError):
        si.parse_checked(pdf(**fault))


def test_a_small_drift_off_the_cell_is_still_read(pdf):
    assert lines(si.parse_checked(pdf(shift=(1, 2.0))))[1]["sizes"] == {"M": 2, "L": 2, "XL": 1, "XXL": 1}


def test_discount_giveaways_and_tax_are_not_layout_changes(pdf):
    for fault in (dict(discount=(2, "10,00")), dict(giveaways="50,00"), dict(total="6.500,00")):
        docs, checks, _ = service.read_oc(pdf(**fault), BRAND)
        assert docs is None
        assert not any("Read the OC with AI" in str(c["Detail"]) for c in service.fails(checks))


def test_the_service_reads_it_and_holds_it_to_issuer_label_and_currency(good):
    docs, checks, _ = service.read_oc(good, BRAND)
    assert docs and not service.fails(checks) and "Sportswear Company" in checks[0]["Detail"]
    for wrong in (dict(oc_label=["OTHER LABEL"]), dict(oc_supplier=["OTHER S.P.A."])):
        docs, checks, _ = service.read_oc(good, dict(BRAND, **wrong))
        (f,) = service.fails(checks)
        assert docs is None and f["Check"] == service.IDENTITY_CHECK
    docs, checks, _ = service.read_oc(good, dict(BRAND, cost_currency="USD"))
    assert docs is None and service.fails(checks)[0]["Check"] == service.CURRENCY_CHECK


def test_a_config_must_name_the_label(tmp_path):
    text = "\n".join(f"{k}: {v}" for k, v in (("vendor", "EXAMPLE ISLAND"), ("adapter", "stoneisland"),
                                               ("cost_multiplier", 2), ("cost_currency", "EUR"),
                                               ("margin_floor", 2), ("join_key", '"{style}{fabric} {colour}"')))
    text += "\nsku_prefix:\n  S/S: ZXSS\n"
    with pytest.raises(brandm.BrandError, match="oc_label"):
        brandm.from_text(text, "test")
    assert brandm.from_text(text + "oc_label: STONE ISLAND\n", "test")["adapter"] == "stoneisland"


# ---- the ERP order export (.xlsx), on tests/si_export_synth.py ----------------------------------------------------
import si_export_synth as X  # noqa: E402


@pytest.fixture
def export(tmp_path):
    def make(**kw):
        return X.si_export(str(tmp_path / "Orders_02-01-2099_99001.xlsx"), **kw)
    return make


def test_the_export_is_read_with_cancelled_lines_left_out_and_named(export):
    docs = si.parse_checked(export())
    (d,) = docs
    t = si.totals(docs)
    assert (t["lines"], t["units"], t["value"]) == (4, 14, 3790)
    assert (d["doc"], d["season"], d["label"], d["currency"], d["date"]) == \
        ("99001", "F/W 99", "STONE ISLAND", "EUR", "02/01/2099")
    assert [l["line_no"] for l in d["lines"]] == [1, 2, 4, 5]
    assert d["cancelled"] == [dict(line_no=9, product="ZZS99Z900505ZP005", colour="ZC003", qty=4, value=800)]
    assert "1 line(s) flagged Cancelled were left out, 4 units, EUR 800.00 (row 9 ZZS99Z900505ZP005 ZC003)" in \
        d["notes"][0]
    assert d["recomputed"] and otb.gate_problems(docs) == []


def test_export_lines_carry_both_code_forms_and_the_sizes_ordered_only(export):
    l = lines(si.parse_checked(export()))[1]
    assert (l["model"], l["style"], l["style_alt"], l["fabric"], l["colour"], l["colour_name"]) == \
        ("ZZS99Z900101", "Z900101", "ZZS99Z900101", "ZP001", "ZC001", "BLACK")
    assert l["sizes"] == {"S": 2, "M": 3, "L": 1} and l["size_run"] == X.RTW
    assert (l["qty"], l["price"], l["line_value"], l["product_class"], l["carryover"]) == (6, 100.0, 600, "CARDIGAN",
                                                                                          True)
    assert code_for(BRAND, l["style"], l["fabric"], l["colour"]) == "Z900101ZP001 ZC001"
    assert code_for(BRAND, l["style"], l["fabric"], l["colour"], BRAND["join_key_alt"], l["style_alt"]) == \
        "ZZS99Z900101ZP001 ZC001"


@pytest.mark.parametrize("season,words,want", [("20991", "SPRING / SUMMER", "S/S 99"), ("20992", "FALL / WINTER",
                                                                                         "F/W 99")])
def test_the_export_s_season_code_and_words_give_the_store_season(export, season, words, want):
    assert si.parse_checked(export(season=season, season_words=words))[0]["season"] == want


def _set(**kv):
    return lambda r: r.update(kv)


def _on(size, **kv):
    return lambda r: r.update(kv) if r["Row"] == 1 and r["Size"] == size else None


@pytest.mark.parametrize("kw,want", [
    (dict(season="20991"), "do not agree on a season"),
    (dict(season="2099"), "do not agree on a season"),
    (dict(edit=_on("M", Value=301)), "3 x 100 = 300.00 != line value 301"),
    (dict(edit=_on("M", **{"Disc.%": "10"})), "a discount"),
    (dict(edit=_on("M", **{"Value net Disc.": 270})), "a discount"),
    (dict(edit=_on("M", Price=90, Value=270, **{"Value net Disc.": 270})), "more than one product, colour, price"),
    (dict(edit=_on("M", Color="ZC009")), "more than one product, colour, price"),
    (dict(edit=_on("M", Cancelled=1)), "more than one product, colour, price"),
    (dict(edit=_on("M", Size="S")), "a size twice"),
    (dict(edit=_on("M", Qty="3")), "is not a number"),
    (dict(edit=_on("M", Qty=1.5, Value=150, **{"Value net Disc.": 150})), "is not a number"),
    (dict(edit=_on("M", Cancelled=2)), "not a yes or no"),
    (dict(edit=_on("M", **{"Disabled Product": 1})), "Disabled"),
    (dict(edit=_on("M", **{"Gender descr.": "WOMAN"})), "men's lines only"),
    (dict(edit=_on("M", Product="ZZS99Z900101ZP009")), "do not make one model"),
    (dict(edit=_on("M", **{"Style ST3K": "ZZS99Z900199"})), "do not make one model"),
    (dict(edit=_on("M", Product="ZZS99Z900199ZP001", **{"Style ST3K": "ZZS99Z900199"})), "do not make one model"),
    (dict(edit=lambda r: r.update({"Order #": 99002}) if r["Row"] == 5 else None), "2 values of Order #"),
    (dict(edit=lambda r: r.update(Currency="USD") if r["Row"] == 5 else None), "2 values of Currency"),
    (dict(drop=("Cancelled",)), "not Stone Island's order export"),
    (dict(lines=[X.LINES[-1]]), "no line of the order is left"),
])
def test_export_faults_hold_the_order(export, kw, want):
    with pytest.raises(otb.GateError) as e:
        si.parse_checked(export(**kw))
    assert any(want in str(p) for p in e.value.problems), e.value.problems


def test_a_line_of_no_units_is_left_out_and_said(export):
    d = si.parse_checked(export(lines=X.LINES[:1] + [(3, "Z9009", "09", "VEST", "ZP009", "ZC001", "BLACK", X.RTW, {}, 50,
                                                      False, 0)]))[0]
    assert [l["line_no"] for l in d["lines"]] == [1] and "row 3 ZZS99Z900909ZP009 ZC001 orders no units" in d["notes"][0]


def test_the_service_reads_the_export_warns_it_is_not_the_confirmation_and_holds_it_to_label_and_currency(export):
    path = export()
    cfg = {k: v for k, v in BRAND.items() if k != "oc_supplier"}
    docs, checks, _ = service.read_oc(path, cfg)
    assert docs and not service.fails(checks) and "order export (.xlsx)" in checks[0]["Detail"]
    warn = {c["Check"]: c["Detail"] for c in checks if c["Result"] == "WARN"}
    assert "not its Order Confirmation" in warn[service.SOURCE_CHECK]
    assert "flagged Cancelled" in warn[service.NOTES_CHECK] and "export prints none" in warn[service.TOTALS_CHECK]
    docs, checks, _ = service.read_oc(path, BRAND)   # oc_supplier set: the export prints none, oc_label holds it
    assert docs and not service.fails(checks)
    for wrong in (dict(oc_label=["OTHER LABEL"]), dict(oc_supplier=["OTHER S.P.A."], oc_label=None)):
        docs, checks, _ = service.read_oc(path, dict(BRAND, **wrong))
        (f,) = service.fails(checks)
        assert docs is None and f["Check"] == service.IDENTITY_CHECK
    docs, checks, _ = service.read_oc(export(label="OTHER LINE"), cfg)
    assert docs is None and service.fails(checks)[0]["Check"] == service.IDENTITY_CHECK
    docs, checks, _ = service.read_oc(path, dict(cfg, cost_currency="USD"))
    assert docs is None and service.fails(checks)[0]["Check"] == service.CURRENCY_CHECK


def test_a_pdf_read_is_not_called_an_export_and_another_file_kind_is_refused(good, tmp_path):
    assert si.reader_warnings(si.parse_checked(good)) == []
    other = tmp_path / "order.csv"
    other.write_text("a,b\n")
    with pytest.raises(otb.GateError, match="takes the Order Confirmation .pdf or the order export .xlsx"):
        si.parse_checked(str(other))


def test_the_export_s_season_is_checked_against_the_season_picked(export):
    (d,) = si.parse_checked(export())
    assert draft.printed_season_rows([d], dict(BRAND, season="F/W 99"))[0]["Result"] == "PASS"
    assert draft.printed_season_rows([d], dict(BRAND, season="S/S 99"))[0]["Result"] == "WARN"


def test_an_export_draft_s_totals_row_is_not_a_pass_and_the_pdf_s_still_is(export, good):
    from test_oc_tool import _hist, _tags
    from oc import catalog as catm
    import test_oc_tool as T
    import csv
    p = export().replace(".xlsx", "-catalog.csv")
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=T.CAT_COLS)
        w.writeheader()
    cat = catm.load(p)
    for path, want in ((export(), "INFO"), (good, "PASS")):
        docs = si.parse_checked(path)
        _, _, checks, _ = draft.build(docs, dict(BRAND, season="F/W 99"), cat, _hist(), _tags())
        (row,) = [c for c in checks if c["Check"] == "OC totals reproduced (parsed = printed)"]
        assert row["Result"] == want
        assert ("nothing to compare" in row["Detail"]) is (want == "INFO")
