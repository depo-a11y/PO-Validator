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
