"""The Richemont reader (oc/adapters/richemont.py): the article code read from its end, both number forms, every gate,
the identity checks, and every printed amount and count changed one at a time.

Synthetic PDFs (tests/oc_synth_richemont.py: invented codes, prices, numbers and EANs, years 2099) always. Real PDFs
only when OC_FIXED_PDF_DIR points at a local folder of them: order confirmations copied in as RICH_<anything>.pdf, a
maison's shipping invoices as RICHNEG_INV_<anything>.pdf and consolidated packing lists as RICHNEG_PL_<anything>.pdf."""
import copy
import glob
import os
import re

import pdfplumber
import pytest

import test_oc_tool as base
from oc import brand as brandm, draft as draftm, service
from oc.adapters import otb, richemont
from oc.draft import oc_lines
from oc.resolve import NO_RRP
from oc_synth import Page, write
from oc_synth_richemont import ARTICLES, CUSTOMER, LABEL, ean, richemont_pdf
from test_oc_ai import _catalog as _empty_catalog

UNITS, VALUE = 11, 6352.89   # ARTICLES' quantities and their qty x wholesale, summed


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "rich.pdf")


def words_of(pdf):
    with pdfplumber.open(pdf) as p:
        return [page.extract_words() for page in p.pages]


def problems(pdf):
    return richemont.parse(pdf)[1]


def _cfg(**kw):
    return {**base.BRAND, "adapter": "richemont", "vendor": "TEST MAISON", "oc_supplier": ["maison.test"],
            "oc_label": [LABEL], "oc_customer": [CUSTOMER], "join_key": "{style} {colour}", **kw}


# ---- what it reads ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("fmt", ["eu", "us"])
def test_both_number_forms_reproduce_the_printed_totals(path, fmt):
    docs = richemont.parse_checked(richemont_pdf(path, fmt=fmt))
    t = richemont.totals(docs)
    assert (t["docs"], t["lines"], t["units"], t["value"]) == (1, 5, UNITS, VALUE)
    assert (t["printed_units"], t["printed_value"]) == (UNITS, VALUE)
    assert otb.gate_problems(docs) == []


def test_the_code_is_read_from_its_end_by_the_printed_size(path):
    lines = richemont.parse_checked(richemont_pdf(path))[0]["lines"]
    assert [(l["style"], l["colour"], l["colour_code"], l["sizes"]) for l in lines] == [
        ("ZZ9P0001Z001Z", "Z01", "Z01", {"36": 1, "38": 2}),
        ("ZZ9V0002W002Z", "Z02", "Z02", {"36": 2}),
        ("ZZ1S0003ZZ003", "Z03", "Z03", {"TU": 1}),          # TU prints its suffix as U
        ("ZZ9V0004D004Z", "Z04", "Z04", {"S": 1, "M": 3}),   # a letter size is its own suffix
        ("ZZ9V0005W005Z", "Z05", "Z05", {"40": 1}),          # the size alone wrapped onto the next row
    ]
    assert [l["size_run"] for l in lines][3] == ["S", "M"]
    assert [l["articles"] for l in lines][0] == {"36": "ZZ9P0001Z001ZZ0136", "38": "ZZ9P0001Z001ZZ0138"}


def test_description_colour_name_ean_and_prices(path):
    l0, l1, l2, *_ = richemont.parse_checked(richemont_pdf(path))[0]["lines"]
    assert (l0["description"], l0["colour_name"], l0["product_class"]) == ("TEST PANTS DENIM", "NOIR TEST",
                                                                          "TEST PANTS DENIM")
    assert l2["colour_name"] == "BEIGE TEST 2"   # a colour name may end in a digit
    assert l0["ean"] == {"36": ean(1), "38": ean(2)} and l1["ean"] == {"36": ean(3)}
    assert (l0["price"], l0["qty"], l0["line_value"]) == (456.78, 3, 1370.34)
    assert (l1["price"], l1["qty"], l1["line_value"]) == (1012.34, 2, 2024.68)
    assert [l["line_no"] for l in richemont.parse_checked(path)[0]["lines"]] == [1, 2, 3, 4, 5]


def test_the_head(path):
    d = richemont.parse_checked(richemont_pdf(path))[0]
    assert (d["doc"], d["date"], d["label"], d["issuer"], d["customer_number"]) == (
        "990000001", "01/02/2099", LABEL, "maison.test", CUSTOMER)
    assert (d["po"], d["po_date"], d["currency"], d["pages"]) == ("TEST RTW 99", "01.01.2099", "EUR", [1, 2, 3])
    assert (d["deliver_from"], d["deliver_to"]) == ("01.02.2099", "31.03.2099")
    assert {l["deliver_to"] for l in d["lines"]} == {"31.03.2099"}


def test_the_join_key_is_style_then_colour_code(path):
    cfg = brandm.from_mapping(_cfg(), "t")
    codes = [l["code"] for l in oc_lines(richemont.parse_checked(richemont_pdf(path)), cfg)]
    assert codes[:2] == ["ZZ9P0001Z001Z Z01", "ZZ9V0002W002Z Z02"]


def test_an_article_whose_ean_is_on_the_next_page_is_read(path):
    docs = richemont.parse_checked(richemont_pdf(path, split_block=True))
    assert richemont.totals(docs)["units"] == UNITS and docs[0]["lines"][3]["ean"]["S"] == ean(5)


# ---- RSP* -------------------------------------------------------------------------------------------------------
def test_rsp_is_an_rrp_in_the_documents_currency(path):
    l0 = richemont.parse_checked(richemont_pdf(path))[0]["lines"][0]
    assert (l0["rrp"], l0["rrp_currency"], l0["rrp_found"], l0["rrp_note"]) == (1234.0, "EUR", "RSP* EUR 1 234,00",
                                                                                None)


def test_rsp_with_no_footnote_naming_it_is_not_an_rrp(path):
    l0 = richemont.parse_checked(richemont_pdf(path, footnote=False))[0]["lines"][0]
    assert (l0["rrp"], l0["rrp_currency"], l0["rrp_found"]) == (None, None, None)
    assert "not read as an RRP" in l0["rrp_note"]


def test_a_eur_rsp_is_named_in_the_review_and_never_the_price(path, tmp_path):
    from oc import catalog as catm
    docs = richemont.parse_checked(richemont_pdf(path))
    cfg = brandm.with_season(brandm.from_mapping(_cfg(), "t"), "S/S 27")
    rows, review, checks, _ = draftm.build(docs, cfg, catm.load(_empty_catalog(tmp_path)), base._hist(), base._tags())
    new = [r for r in rows if r["Command"] == "NEW"]
    assert new and {r["Variant Price"] for r in new} == {None}
    why = next(x["Why"] for x in review if x["Code"] == "ZZ9P0001Z001Z Z01" and x["Column"] == "Variant Price")
    assert why.startswith(NO_RRP) and "the brand's RRP is EUR 1234" in why and "not an AUD price" in why


# ---- number forms -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("cell,printed", [((0, "whl"), "456.78"), ((2, "total"), "2,024.68"), ((0, "rsp"), "1,234.00")])
def test_a_confirmation_that_mixes_the_two_forms_is_refused(path, cell, printed):
    (p,) = problems(richemont_pdf(path, amounts={cell: printed}))
    assert isinstance(p, otb.NotLayout) and "mix" in p and "number format" in p


@pytest.mark.parametrize("printed", ["1.234,00", "1 234.00", "456,7", "456", "1,234,00"])
def test_an_amount_in_neither_form_is_refused_not_guessed(path, printed):
    (p,) = problems(richemont_pdf(path, amounts={(0, "rsp"): printed}))
    assert isinstance(p, otb.NotLayout) and f"amount '{printed}'" in p and "will not guess" in p


def test_a_us_confirmation_reads_comma_thousands(path):
    docs = richemont.parse_checked(richemont_pdf(path, fmt="us"))
    assert docs[0]["lines"][1]["price"] == 1012.34 and docs[0]["lines"][0]["rrp_found"] == "RSP* EUR 1,234.00"


def test_a_count_in_the_wrong_form_is_refused(path):
    assert any("is not a count" in p for p in problems(richemont_pdf(path, sub=("1,1", "6 352,89"))))


# ---- gates ------------------------------------------------------------------------------------------------------
def test_an_article_whose_total_is_not_qty_times_wholesale_is_refused(path):
    (p,) = problems(richemont_pdf(path, amounts={(1, "total"): "913,57"}))
    assert "ZZ9P0001Z001ZZ0138: 2 x 456.78 = 913.56 != line value 913.57" in p and service.NOT_LAYOUT.search(p)


def test_two_article_errors_that_cancel_out_are_each_refused(path):
    probs = problems(richemont_pdf(path, amounts={(0, "total"): "457,78", (1, "total"): "912,56"}))
    assert sum("!= line value" in p for p in probs) == 2


@pytest.mark.parametrize("sub,total,needle", [
    (("12", "6 352,89"), None, "its lines add up to 11 units, but it prints a total of 12"),
    (("11", "6 353,89"), "6 353,89", "its lines add up to EUR 6,352.89, but it prints a net total of EUR 6,353.89"),
])
def test_the_lines_must_reproduce_subtotal_and_total(path, sub, total, needle):
    assert any(needle in p for p in problems(richemont_pdf(path, sub=sub, total=total)))


def test_a_total_other_than_the_subtotal_is_refused_not_spread(path):
    (p,) = problems(richemont_pdf(path, total="6 301,17"))
    assert isinstance(p, otb.NotLayout) and "is not the SUBTOTAL 6 352,89 (a discount or charge)" in p


def test_an_ean_with_a_wrong_check_digit_is_refused(path):
    bad = ean(3)[:-1] + str((int(ean(3)[-1]) + 1) % 10)
    (p,) = problems(richemont_pdf(path, eans={2: bad}))
    assert isinstance(p, otb.NotLayout) and f"EAN {bad} fails its GS1 check digit" in p


def test_an_ean_row_that_is_not_thirteen_digits_is_refused(path):
    assert any("is not 'EAN: <13 digits>'" in p for p in problems(richemont_pdf(path, eans={2: "200000000003"})))


def test_ean_check_digits():
    assert [richemont.ean_ok(ean(n)) for n in range(1, 30)] == [True] * 29
    assert not richemont.ean_ok("2000000000016") and not richemont.ean_ok("2000000000025")


# ---- the article code -------------------------------------------------------------------------------------------
def _with(article, i=0):
    out = list(ARTICLES)
    out[i] = article
    return out


def test_a_code_that_does_not_end_with_its_size_is_refused(path):
    arts = _with(("ZZ9P0001Z001ZZ0136", ["TEST PANTS DENIM,", "NOIR TEST, 34"], 1, 1234.0, 456.78))
    assert any("does not end with one suffix for its size '34'" in p for p in problems(richemont_pdf(path, arts)))


def test_a_code_ending_with_both_tu_and_its_suffix_is_refused(path):
    arts = _with(("ZZ1S0003ZZ003ZTU", ["TEST GOATSKIN,", "BEIGE TEST 2, TU"], 1, 1573.0, 417.9), 3)
    assert any("does not end with one suffix for its size 'TU'" in p for p in problems(richemont_pdf(path, arts)))


@pytest.mark.parametrize("code,size,want", [
    ("ZZ9P0001Z001ZZ0136", "36", ("ZZ9P0001Z001Z", "Z01", "36")),
    ("ZZ1S0003ZZ003Z03U", "TU", ("ZZ1S0003ZZ003", "Z03", "U")),
    ("ZZ1S0003ZZ003Z03TU", "TU", None),   # ends with both TU and U: where the colour code starts is a guess
    ("ZZ9V0004D004ZZ04XS", "XS", ("ZZ9V0004D004Z", "Z04", "XS")),
    ("ZZ9Z99936", "36", ("ZZ9Z", "999", "36")),     # the shortest style read
    ("ZZ9999936", "36", ("ZZ99", "999", "36")),
    ("ZZ999936", "36", None),     # a style under 4 characters
    ("ZZ9P0001Z001ZZ0136", "38", None),
    ("ZZ9P0001Z001ZZ0136", "", None),
])
def test_split_code(code, size, want):
    assert richemont.split_code(code, size) == want


def test_a_description_without_its_colour_and_size_fields_is_refused(path):
    arts = _with(("ZZ9P0001Z001ZZ0136", ["TEST PANTS DENIM NOIR 36"], 1, 1234.0, 456.78))
    assert any("is not '<description>, <colour>, <size>'" in p for p in problems(richemont_pdf(path, arts)))


def test_an_article_printed_twice_is_refused(path):
    arts = list(ARTICLES) + [ARTICLES[0]]
    assert any(isinstance(p, otb.NotLayout) and "article printed twice" in p
               for p in problems(richemont_pdf(path, arts, sub=("12", "6 809,67"), total="6 809,67")))


def test_sizes_of_one_style_and_colour_that_disagree_on_its_colour_name_are_refused(path):
    arts = _with(("ZZ9P0001Z001ZZ0138", ["TEST PANTS DENIM,", "ECRU TEST, 38"], 2, 1234.0, 456.78), 1)
    assert any("where the style's other sizes print 'TEST PANTS DENIM, NOIR TEST'" in p
               for p in problems(richemont_pdf(path, arts)))


def test_one_style_and_colour_at_two_prices_is_two_lines(path):
    arts = _with(("ZZ9P0001Z001ZZ0138", ["TEST PANTS DENIM,", "NOIR TEST, 38"], 2, 1234.0, 456.79), 1)
    docs = richemont.parse_checked(richemont_pdf(path, arts, sub=("11", "6 352,91"), total="6 352,91"))
    assert [(l["style"], l["sizes"], l["price"]) for l in docs[0]["lines"][:2]] == [
        ("ZZ9P0001Z001Z", {"36": 1}, 456.78), ("ZZ9P0001Z001Z", {"38": 2}, 456.79)]


# ---- pages and layout -------------------------------------------------------------------------------------------
def test_a_missing_page_is_refused(path):
    assert any(isinstance(p, otb.NotLayout) and "a page of the confirmation is missing" in p
               for p in problems(richemont_pdf(path, drop_page=2)))


def test_a_missing_first_page_is_refused(path):
    assert any("page(s) 1-1 of that confirmation are not in the PDF" in p
               for p in problems(richemont_pdf(path, drop_page=1)))


def test_a_page_for_another_customer_number_is_refused(path):
    assert any(isinstance(p, otb.NotLayout) and "customer number '990002', page 1 says '990001'" in p
               for p in problems(richemont_pdf(path, other_customer={2: "990002"})))


@pytest.mark.parametrize("shift", [-20.0, -30.0])   # -30 runs the header word into RSP*: no table header at all
def test_a_moved_column_header_is_a_layout_change_and_nothing_else(path, shift):
    probs = problems(richemont_pdf(path, shift={"Wholesale": shift}))
    assert probs and not any(isinstance(p, otb.NotLayout) or service.NOT_LAYOUT.search(p) for p in probs)


def test_a_word_outside_every_column_is_refused(path):
    probs = problems(richemont_pdf(path, nudge={"total": 8.0}))   # past the Total header's right edge
    assert sum("is under no column (layout changed)" in p for p in probs) == len(ARTICLES)
    assert not any(isinstance(p, otb.NotLayout) or service.NOT_LAYOUT.search(p) for p in probs)


@pytest.mark.parametrize("col,header", [("rsp", "RSP*"), ("whl", "Wholesale Price"), ("total", "Total Price")])
def test_an_amount_not_right_aligned_under_its_header_is_refused(path, col, header):
    assert problems(richemont_pdf(path, nudge={col: -3.5})) == []      # within the tolerance
    probs = problems(richemont_pdf(path, nudge={col: -6.0}))          # still in its column, off its header's edge
    assert len(probs) == len(ARTICLES) and all(f"{header} '" in p and "is not right-aligned" in p for p in probs)


def test_a_row_below_an_unreadable_row_is_refused(path):
    pdf = richemont_pdf(path)
    pages = words_of(pdf)
    first = next(w for w in pages[0] if w["text"] == "ZZ9V0002W002ZZ0236")
    pages[0].append(dict(first, text="Discount", x0=160.0, x1=200.0, top=first["top"] - 10.5))
    _, probs = richemont.parse_words(pages)
    assert any("below the unreadable row 'Discount'" in p for p in probs)


def _row(words, lead):
    top = next(w["top"] for w in words if w["text"] == lead)
    return [w for w in words if abs(w["top"] - top) <= 3]


def test_a_confirmation_printed_twice_in_one_pdf_is_refused(path):
    pages = words_of(richemont_pdf(path))
    _, probs = richemont.parse_words(pages + copy.deepcopy(pages))
    assert any(isinstance(p, otb.NotLayout) and "this confirmation is printed twice in the PDF" in p for p in probs)


def test_an_article_after_the_total_is_refused(path):
    pages = words_of(richemont_pdf(path))
    total = _row(pages[1], "TOTAL")[0]["top"]
    pages[1] += [dict(w, top=total + 12.0) for w in _row(pages[1], "ZZ9V0005W005ZZ0540")]
    assert any("article ZZ9V0005W005ZZ0540 after the confirmation's TOTAL" in p for p in richemont.parse_words(pages)[1])


def test_an_article_with_no_ean_row_is_refused(path):
    pages = words_of(richemont_pdf(path))
    ean_top = next(w["top"] for w in pages[0] if w["text"] == ean(1))
    pages[0] = [w for w in pages[0] if abs(w["top"] - ean_top) > 3]
    assert any("article ZZ9P0001Z001ZZ0136 has no EAN row" in p for p in richemont.parse_words(pages)[1])


def test_a_page_with_no_table_header_before_the_total_is_refused(path):
    pages = words_of(richemont_pdf(path))
    pages[0] = [w for w in pages[0] if w not in _row(pages[0], "Article")]
    assert any("990000001 p1: no table header" in p for p in richemont.parse_words(pages)[1])


def test_the_total_rows_currency_is_the_documents(path):
    assert richemont.parse_checked(richemont_pdf(path, currency="USD"))[0]["currency"] == "USD"
    docs, checks, _ = service.read_oc(path, _cfg())
    assert docs is None and [c["Check"] for c in service.fails(checks)] == [service.CURRENCY_CHECK]


def test_a_subtotal_value_off_on_its_own_is_refused(path):
    (p,) = problems(richemont_pdf(path, sub=("11", "6 353,89")))
    assert isinstance(p, otb.NotLayout) and "TOTAL EUR 6 352,89 is not the SUBTOTAL 6 353,89" in p


def test_the_page_lists_the_reader_with_its_customer_number(tmp_path, monkeypatch):
    from test_oc_page import _page_with_brand
    at = _page_with_brand(tmp_path, monkeypatch, "adapter: otb\noc_label: MM\n")
    (exp,) = [e for e in at.expander if e.label == "My brand is not in the list"]
    text = " ".join(m.value for m in exp.markdown)
    assert "`adapter: richemont` for Richemont's order confirmations (Alaïa), with `oc_customer`" in text


def test_a_maisons_shipping_invoice_is_refused_by_name(path):
    probs = problems(richemont_pdf(path, title=f"{LABEL} Shipping invoice 9900000099"))
    assert probs == [otb.NotLayout(f"p1: {LABEL}'s Shipping invoice 9900000099, not an order confirmation")]
    assert isinstance(probs[0], otb.NotLayout)


def test_a_refused_invoice_is_not_pointed_at_the_ai_reader(path):
    docs, checks, _ = service.read_oc(richemont_pdf(path, title=f"{LABEL} Shipping invoice 9900000099"), _cfg())
    (f,) = service.fails(checks)
    assert docs is None and "not an order confirmation" in f["Detail"] and service.AI_HINT not in f["Detail"]


@pytest.mark.parametrize("kw", [dict(amounts={(0, "whl"): "456.78"}), dict(amounts={(0, "rsp"): "1.234,00"}),
                                dict(total="6 301,17"), dict(eans={2: "2000000000030"}), dict(drop_page=1),
                                dict(other_customer={2: "990002"}), dict(sub=("12", "6 352,89")),
                                dict(amounts={(1, "total"): "913,57"})])
def test_refusals_that_are_no_layout_change_carry_no_ai_hint(path, kw):
    docs, checks, _ = service.read_oc(richemont_pdf(path, **kw), _cfg())
    fails = service.fails(checks)
    assert docs is None and fails and all(service.AI_HINT not in f["Detail"] for f in fails)


def test_a_layout_change_carries_the_ai_hint(path):
    docs, checks, _ = service.read_oc(richemont_pdf(path, shift={"Wholesale": -30.0}), _cfg())
    assert docs is None and any(service.AI_HINT in f["Detail"] for f in service.fails(checks))


def test_a_pdf_with_no_text_is_refused_saying_so(path):
    assert richemont.parse(write(path, [Page(595.0, 842.0)])) == ([], [
        "the PDF has no text layer (a scan?); this reader reads printed text by position"])


# ---- identity through the service -------------------------------------------------------------------------------
def test_the_service_reads_it_with_the_built_in_reader(path):
    docs, checks, _ = service.read_oc(richemont_pdf(path), _cfg())
    assert docs and not service.fails(checks)
    assert "the Richemont order confirmation" in checks[0]["Detail"] and checks[0]["Result"] == "INFO"


@pytest.mark.parametrize("kw,needle", [
    (dict(oc_customer=["990002"]), "990000001 is for Customer Number '990001', not 990002"),
    (dict(oc_label=["OTHER MAISON SAS"]), "990000001 is for label 'TËST MAISON SAS', not OTHER MAISON SAS"),
    (dict(oc_supplier=["other.test"]), "990000001 is from 'maison.test', not other.test"),
])
def test_another_customer_maison_or_issuer_is_refused(path, kw, needle):
    docs, checks, _ = service.read_oc(richemont_pdf(path), _cfg(**kw))
    (f,) = service.fails(checks)
    assert docs is None and f["Check"] == service.IDENTITY_CHECK and needle in f["Detail"]


def test_a_label_printed_decomposed_is_read_composed(path):
    import unicodedata
    pages = words_of(richemont_pdf(path))
    for w in pages[0] + pages[1]:
        w["text"] = unicodedata.normalize("NFD", w["text"])
    assert unicodedata.normalize("NFD", LABEL) != LABEL
    docs, probs = richemont.parse_words(pages)
    assert probs == [] and docs[0]["label"] == LABEL


def test_a_config_with_no_customer_number_fails_closed(path):
    docs = richemont.parse_checked(richemont_pdf(path), brand_cfg=_cfg(oc_customer=None))
    assert docs[0]["identity_problems"] == ["990000001 is for Customer Number '990001', not one the brand config "
                                            "names (it sets no oc_customer)"]
    assert "identity" not in richemont.parse_checked(path)[0]   # no config, nothing checked or claimed


def test_a_richemont_config_must_name_issuer_maison_and_customer():
    with pytest.raises(brandm.BrandError, match="adapter: richemont needs oc_supplier and oc_label and oc_customer"):
        brandm.from_mapping(dict(base.BRAND, adapter="richemont", oc_label=None), "t")
    with pytest.raises(brandm.BrandError, match="adapter: richemont needs oc_customer"):
        brandm.from_mapping(dict(_cfg(), oc_customer=None), "t")
    cfg = brandm.from_mapping(dict(_cfg(), oc_customer="990001"), "t")
    assert cfg["oc_customer"] == ["990001"]


def test_an_unquoted_customer_number_is_refused_at_load():
    with pytest.raises(brandm.BrandError, match="oc_customer is a customer number in quotes"):
        brandm.from_mapping(dict(_cfg(), oc_customer=990001), "t")


def test_the_service_refuses_another_cost_currency(path):
    docs, checks, _ = service.read_oc(richemont_pdf(path), _cfg(cost_currency="USD"))
    assert docs is None and [c["Check"] for c in service.fails(checks)] == [service.CURRENCY_CHECK]


# ---- every printed amount and count, changed one at a time ------------------------------------------------------
def amount_words(pages):
    """(page, word index) of every printed quantity, wholesale price, line total, SUBTOTAL figure and TOTAL figure:
    words with a digit right of the description (x0 > 236) in a row led by an article code, SUBTOTAL or TOTAL,
    leaving out the RSP* column (x1 at most 413 and x0 past the Unit column), which no gate checks."""
    out = []
    for pno, words in enumerate(pages):
        for _, row in richemont.rows_of(words):
            lead = row[0]["text"]
            if lead not in ("SUBTOTAL", "TOTAL") and not (re.fullmatch(r"[A-Z0-9]{8,}", lead) and re.search(r"\d", lead)):
                continue
            for w in row[1:]:
                if w["x0"] > 236 and re.search(r"\d", w["text"]) and not (294 < w["x0"] and w["x1"] <= 413):
                    out.append((pno, words.index(w)))
    return out


def bump(s):
    """The first digit of s, plus one (9 becomes 1, so the figure never loses its leading digit)."""
    i = next(i for i, c in enumerate(s) if c.isdigit())
    return s[:i] + ("1" if s[i] == "9" else str(int(s[i]) + 1)) + s[i + 1:]


def every_amount_mutant_is_refused(pages):
    docs, probs = richemont.parse_words(copy.deepcopy(pages))
    assert docs and probs == []
    spots = amount_words(pages)
    for pno, i in spots:
        bad = copy.deepcopy(pages)
        bad[pno][i]["text"] = bump(bad[pno][i]["text"])
        assert richemont.parse_words(bad)[1], (pno, pages[pno][i]["text"])
    return spots


@pytest.mark.parametrize("fmt", ["eu", "us"])
def test_every_printed_amount_and_count_changed_is_refused(path, fmt):
    spots = every_amount_mutant_is_refused(words_of(richemont_pdf(path, fmt=fmt)))
    # each article's qty, wholesale and total, a second word for each eu amount over 999 (its thousands), then
    # SUBTOTAL's units and value and TOTAL's value (6 352,89: two words each in eu)
    thousands = sum(v >= 1000 for *_, q, rsp, whl in ARTICLES for v in (whl, q * whl)) if fmt == "eu" else 0
    assert len(spots) == 3 * len(ARTICLES) + thousands + (1 + 2 + 2 if fmt == "eu" else 1 + 1 + 1)


# ---- real PDFs, local only --------------------------------------------------------------------------------------
REAL = os.environ.get("OC_FIXED_PDF_DIR")
needs_real = pytest.mark.skipif(not REAL, reason="set OC_FIXED_PDF_DIR to a local folder of real order-confirmation "
                                                 "PDFs")


def _real(pattern):
    files = sorted(glob.glob(os.path.join(REAL, pattern)))
    assert files, f"no {pattern} in {REAL}"
    return files


@needs_real
def test_real_confirmations_every_amount_and_count_changed_is_refused():
    for f in _real("RICH_*.pdf"):
        assert every_amount_mutant_is_refused(words_of(f)), f


@needs_real
def test_real_confirmations_split_every_code_into_style_colour_and_size():
    for f in _real("RICH_*.pdf"):
        for l in richemont.parse_checked(f)[0]["lines"]:
            for size, code in l["articles"].items():
                assert code.startswith(l["style"] + l["colour"]) and len(l["colour"]) == 3, f
                assert code[len(l["style"]) + 3:] in (size, richemont.SUFFIX.get(size)), f
                assert richemont.ean_ok(l["ean"][size]), f


@needs_real
def test_real_shipping_invoices_are_refused_by_name_and_packing_lists_are_not_read():
    for f in _real("RICHNEG_INV_*.pdf"):
        docs, probs = richemont.parse(f)
        assert docs == [] and len(probs) == 1 and isinstance(probs[0], otb.NotLayout), f
        assert "Shipping invoice" in probs[0] and "not an order confirmation" in probs[0], f
    for f in _real("RICHNEG_PL_*.pdf"):
        assert richemont.parse(f) == ([], []), f
