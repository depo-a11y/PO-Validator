"""Draft rules a brand config opts into (title_style_number, colour_name_from_oc), the newest-season Type when live
siblings disagree, and the colour-letter WARN: on a synthetic catalog (tests/test_oc_tool.py's helpers), no real
data."""
import csv

import pytest

from oc import catalog as catm
from oc.draft import COLOUR_LETTER_CHECK, PLACEHOLDER_BODY_CHECK, TYPE_DISPUTE_CHECK, build
from test_oc_tool import BRAND, CAT_COLS, _hist, _tags, _variant

SI = dict(BRAND, vendor="EXAMPLE ISLAND", adapter="stoneisland", colour_families={"BLACK": ["black"],
                                                                                  "GREY": ["grey"]})
SWEATER, POLO = "MEN CLOTHING KNITWEARS SWEATERS", "MEN CLOTHING KNITWEARS POLO"


def _product(pid, title, ptype, code, colour, season, created, status="Active"):
    r = _variant(pid, title, ptype, status, code, colour, "M", f"ZXFW26{pid}", "500.00", "500.00", "300.00", True,
                 vendor="EXAMPLE ISLAND")
    r.update({catm.SEASON: season, "Created At": created})
    return r


@pytest.fixture
def cat(tmp_path):
    rows = [
        # a live sibling whose title carries a cut-off style number (Z90000 for Z900001)
        _product("1", "Z90000 Wool Crew Neck in Black", SWEATER, "Z900001ZP001 ZC001", "BLACK", "F/W 25",
                 "2025-01-01 10:00:00 +1100"),
        # siblings of Z900002ZP002 that disagree on Type: the newest season is S/S 27, the newest created is F/W 26
        _product("2", "Z900002 Half-Zip in Black", SWEATER, "Z900002ZP002 ZC001", "BLACK", "S/S 27",
                 "2025-02-01 10:00:00 +1100"),
        _product("3", "Z900002 Half-Zip in Grey", POLO, "Z900002ZP002 ZC003", "GREY", "F/W 26",
                 "2026-06-01 10:00:00 +1100"),
        # live colour R9099 of Z900004ZP004; the order carries Q9099
        _product("4", "Z900004 Down Jacket in Black", "MEN CLOTHING JACKETS PUFFER", "Z900004ZP004 R9099", "BLACK",
                 "F/W 26", "2026-06-01 10:00:00 +1100"),
    ]
    p = tmp_path / "catalog.csv"
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CAT_COLS)
        w.writeheader()
        w.writerows(rows)
    return catm.load(str(p))


def _line(n, style, fabric, colour, pclass, colour_name=None):
    return dict(line_no=n, style=style, fabric=fabric, colour=colour, colour_name=colour_name, product_class=pclass,
                sizes={"M": 1}, qty=1, price=100.0, line_value=100.0)


LINES = [_line(1, "Z900001", "ZP001", "ZC002", "CREW NECK", "BLUE GREY"),   # sibling's title, cut-off number
         _line(2, "Z900009", "ZP009", "ZC001", "JACKET", "BLACK"),          # no sibling: a title from the class
         _line(3, "Z900002", "ZP002", "ZC004", "HALF-ZIP", "BLACK"),        # siblings disagree on Type
         _line(4, "Z900004", "ZP004", "Q9099", "DOWN JACKET", "BLACK")]     # live R9099: first letter only


def _draft(cat, **brand):
    docs = [dict(doc="9001", collection="X", gender="MEN", total_qty=4, net=400.0, currency="EUR", label="X",
                 lines=[dict(l) for l in LINES])]
    rows, review, checks, _ = build(docs, dict(SI, **brand), cat, _hist(), _tags())
    titles = {r["Metafield: my_fields.manufacture_code"]: r["Title"] for r in rows if r["Command"] == "NEW"}
    types = {r["Metafield: my_fields.manufacture_code"]: r["Type"] for r in rows if r["Command"] == "NEW"}
    colours = {r["Metafield: my_fields.manufacture_code"]: r["Option1 Value"] for r in rows if r["Command"] == "NEW"}
    return titles, types, colours, {c["Check"]: c for c in checks}


def test_off_by_default_titles_and_colours_are_as_before(cat):
    titles, _, _, _ = _draft(cat)
    assert titles["Z900001ZP001 ZC002"] == "Z90000 Wool Crew Neck in ZC002"
    assert titles["Z900009ZP009 ZC001"] == "Jacket in Black"


def test_title_style_number_leads_every_new_title_with_the_line_s_own_style(cat):
    titles, _, _, _ = _draft(cat, title_style_number=True)
    assert titles["Z900001ZP001 ZC002"] == "Z900001 Wool Crew Neck in ZC002"   # the sibling's Z90000 dropped
    assert titles["Z900009ZP009 ZC001"] == "Z900009 Jacket in Black"
    assert titles["Z900002ZP002 ZC004"].startswith("Z900002 Half-Zip in ")   # already led by it: unchanged
    assert not titles["Z900002ZP002 ZC004"].startswith("Z900002 Z900002")


def test_colour_name_from_oc_names_a_colour_code_the_catalog_does_not_know(cat):
    titles, _, colours, _ = _draft(cat, title_style_number=True, colour_name_from_oc=True)
    assert titles["Z900001ZP001 ZC002"] == "Z900001 Wool Crew Neck in Blue Grey"
    assert colours["Z900001ZP001 ZC002"] == "GREY"
    assert titles["Z900009ZP009 ZC001"] == "Z900009 Jacket in Black"   # the catalog's name for ZC001 still wins


def test_siblings_that_disagree_on_type_give_the_newest_season_s_and_say_so(cat):
    _, off_types, _, off_checks = _draft(cat)
    assert off_types["Z900002ZP002 ZC004"] != SWEATER and TYPE_DISPUTE_CHECK not in off_checks   # off: the first sibling's
    _, types, _, checks = _draft(cat, type_newest_season=True)
    assert types["Z900002ZP002 ZC004"] == SWEATER
    c = checks[TYPE_DISPUTE_CHECK]
    assert c["Result"] == "WARN" and "Z900002ZP002 ZC004" in c["Detail"] and "S/S 27" in c["Detail"]
    assert types["Z900001ZP001 ZC002"] == SWEATER   # one sibling, no dispute


def test_a_colour_code_one_letter_off_a_live_one_is_warned_and_the_join_is_left_alone(cat):
    titles, _, _, checks = _draft(cat)
    assert "Z900004ZP004 Q9099" in titles   # still NEW
    c = checks[COLOUR_LETTER_CHECK]
    assert c["Result"] == "WARN" and "Z900004ZP004 Q9099 (new) vs live Z900004ZP004 R9099" in c["Detail"]
    assert "ZC002" not in c["Detail"] and "ZC004" not in c["Detail"]


def test_the_two_flags_are_true_or_false():
    from oc import brand as brandm
    text = ("vendor: X\nadapter: otb\noc_label: MM\ncost_multiplier: 2\ncost_currency: EUR\nmargin_floor: 2\n"
            "sku_prefix:\n  S/S: ZXSS\n")
    assert brandm.from_text(text, "t")["title_style_number"] is False
    with pytest.raises(brandm.BrandError, match="title_style_number is true or false"):
        brandm.from_text(text + "title_style_number: yes please\n", "t")
    with pytest.raises(brandm.BrandError, match="colour_name_from_oc is true or false"):
        brandm.from_text(text + "colour_name_from_oc: 1\n", "t")
    assert brandm.from_text(text, "t")["type_newest_season"] is False
    with pytest.raises(brandm.BrandError, match="type_backed_only is true or false"):
        brandm.from_text(text + "type_backed_only: maybe\n", "t")
    with pytest.raises(brandm.BrandError, match="type_newest_season is true or false"):
        brandm.from_text(text + "type_newest_season: newest\n", "t")
    with pytest.raises(brandm.BrandError, match="title_spelling maps a title word"):
        brandm.from_text(text + "title_spelling: [Ss, SS]\n", "t")
    assert brandm.from_text(text + "title_spelling:\n  Ss: SS\n", "t")["title_spelling"] == {"Ss": "SS"}


def test_a_new_title_a_live_handle_or_another_new_product_has_takes_the_next_number(cat):
    global LINES
    saved = LINES
    LINES = saved + [_line(5, "Z900009", "ZP008", "ZC001", "JACKET", "BLACK"),   # same name as line 2, other fabric
                     _line(6, "Z900009", "ZP007", "ZC001", "JACKET", "BLACK")]
    try:
        titles, _, _, checks = _draft(cat, title_style_number=True, colour_name_from_oc=True)
        off, _, _, off_checks = _draft(cat, colour_name_from_oc=True)
    finally:
        LINES = saved
    assert titles["Z900004ZP004 Q9099"] == "Z900004 Down Jacket in Black 2"   # live /z900004-down-jacket-in-black
    assert titles["Z900009ZP009 ZC001"] == "Z900009 Jacket in Black"
    assert titles["Z900009ZP008 ZC001"] == "Z900009 Jacket in Black 2"
    assert titles["Z900009ZP007 ZC001"] == "Z900009 Jacket in Black 3"   # 2 is taken by the NEW one before it
    assert "NEW title does not collide with a live handle" not in checks
    assert "One manufacture code per NEW title" not in checks
    assert off["Z900004ZP004 Q9099"] == "Z900004 Down Jacket in Black"   # off: the sibling's stem, not numbered
    assert off_checks["One manufacture code per NEW title"]["Result"] == "FAIL"


def test_a_confirmed_colour_code_is_named_as_decided_and_stays_new(cat):
    titles, _, _, checks = _draft(cat, colour_codes_confirmed_new=["Z900004ZP004 Q9099"])
    assert "Z900004ZP004 Q9099" in titles
    d = checks[COLOUR_LETTER_CHECK]["Detail"]
    assert "Z900004ZP004 Q9099 (new) vs live Z900004ZP004 R9099 (z900004-down-jacket-in-black): NEW, buyer confirmed " \
           "different colour" in d
    _, _, _, checks = _draft(cat)
    assert ": ask the brand" in checks[COLOUR_LETTER_CHECK]["Detail"]


def test_confirmed_codes_are_a_list_of_codes():
    from oc import brand as brandm
    text = ("vendor: X\nadapter: otb\noc_label: MM\ncost_multiplier: 2\ncost_currency: EUR\nmargin_floor: 2\n"
            "sku_prefix:\n  S/S: ZXSS\n")
    with pytest.raises(brandm.BrandError, match="colour_codes_confirmed_new is a list"):
        brandm.from_text(text + "colour_codes_confirmed_new: Z900004ZP004 Q9099\n", "t")
    assert brandm.from_text(text + "colour_codes_confirmed_new: [Z900004ZP004 Q9099]\n", "t")


SPELLING = {"Ls": "LS", "Ss": "SS", "T-shirt": "T-Shirt"}


def test_title_spelling_writes_the_house_form_of_a_title_cased_class(cat):
    global LINES
    saved = LINES
    LINES = saved + [_line(5, "Z900011", "ZP011", "ZC001", "SS T-SHIRT", "BLACK"),
                     _line(6, "Z900012", "ZP012", "ZC001", "LS POLO", "BLACK"),
                     _line(7, "Z900013", "ZP013", "ZC001", "GLASS JACKET", "BLACK")]   # 'ss' inside a word: kept
    try:
        on, _, _, _ = _draft(cat, title_style_number=True, title_spelling=SPELLING)
        off, _, _, _ = _draft(cat, title_style_number=True)
    finally:
        LINES = saved
    assert on["Z900011ZP011 ZC001"] == "Z900011 SS T-Shirt in Black"
    assert on["Z900012ZP012 ZC001"] == "Z900012 LS Polo in Black"
    assert on["Z900013ZP013 ZC001"] == "Z900013 Glass Jacket in Black"
    assert off["Z900011ZP011 ZC001"] == "Z900011 Ss T-shirt in Black"   # off: as before
    assert off["Z900012ZP012 ZC001"] == "Z900012 Ls Polo in Black"


def test_a_new_body_with_made_in_dash_or_no_composition_is_warned_by_name(cat):
    _, _, _, checks = _draft(cat, title_style_number=True)
    c = checks[PLACEHOLDER_BODY_CHECK]
    assert c["Result"] == "WARN" and c["Detail"].startswith("1 NEW product(s) with 'Made in -'")
    assert "Z900001" not in c["Detail"]   # a live sibling's composition and origin: not named
    assert "Z900009 Jacket in Black (Z900009ZP009 ZC001): composition and made in" in c["Detail"]
    assert c["Detail"].endswith("Fill from the line sheet or the labels")


def test_a_blank_or_tbc_composition_is_a_placeholder_too():
    from oc.draft import _placeholder_body_rows
    def n(code, comp, made):
        return dict(code=code, title=[f"{code} Coat in Black", "rule", ""], comp=(comp, "guess", ""), made=(made, "x", ""))
    (c,) = _placeholder_body_rows([n("Z1", "", "Italy"), n("Z2", "TBC", "Italy"), n("Z3", None, "-"),
                                   n("Z4", "Wool", "Italy")])
    assert c["Detail"].startswith("3 NEW product(s)")
    assert "(Z1): composition;" in c["Detail"] and "(Z2): composition;" in c["Detail"]
    assert "(Z3): composition and made in" in c["Detail"] and "Z4" not in c["Detail"]
    assert _placeholder_body_rows([n("Z4", "Wool", "Italy")]) == []


# ---- a Type no sibling gives (type_backed_only, review 2026-12-11-buyer-7) ----
CARDIGAN, POLOS, HOODIE = "MEN CLOTHING KNITWEARS CARDIGANS", "MEN CLOTHING POLOS", "MEN CLOTHING HOODIES"


@pytest.fixture
def fam(tmp_path):
    rows = [_product(str(10 + i), f"Z80001{i} Wool Cardigan in Black", CARDIGAN, f"Z80001{i}ZP001 ZC001", "BLACK",
                     "F/W 26", "2026-01-01 10:00:00 +1100") for i in range(3)]
    rows += [_product(str(20 + i), f"Z80002{i} Wool Sweater in Black", SWEATER, f"Z80002{i}ZP001 ZC001", "BLACK",
                      "F/W 26", "2026-01-01 10:00:00 +1100") for i in range(9)]
    rows += [_product(str(30 + i), f"Z80003{i} Ls Polo in Black", POLOS, f"Z80003{i}ZP001 ZC001", "BLACK", "F/W 26",
                      "2026-01-01 10:00:00 +1100") for i in range(2)]
    p = tmp_path / "fam.csv"
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CAT_COLS)
        w.writeheader()
        w.writerows(rows)
    return catm.load(str(p))


def _resolver(cat, hist=None, **brand):
    from oc.resolve import Resolver
    return Resolver(dict(SI, **brand), cat, hist or _hist(), _tags())


def test_backed_only_takes_the_type_the_family_s_same_named_products_carry(fam):
    R = _resolver(fam, type_backed_only=True)
    t, src, why = R.product_type("Z800090ZP009 ZC001", "CARDIGAN", "MEN")
    assert t == CARDIGAN and src == "rule" and "on 3 of 3 live products titled 'Cardigan'" in why   # amber, not green
    assert R.type_fallbacks == [("Z800090ZP009 ZC001", CARDIGAN, why)]
    assert _resolver(fam).product_type("Z800090ZP009 ZC001", "CARDIGAN", "MEN")[0] == SWEATER   # off: the family vote


def test_backed_only_leaves_blank_what_too_few_or_no_titles_back(fam):
    R = _resolver(fam, type_backed_only=True)
    assert R.product_type("Z800091ZP009 ZC001", "LS POLO", "MEN")[0] == ""   # 2 products titled 'Ls Polo': no backing
    assert R.product_type("Z800092ZP009 ZC001", "GILET", "MEN")[0] == ""     # nothing titled so: no family vote
    assert R.type_fallbacks == []


def test_backed_only_leaves_blank_a_title_match_split_between_types(fam):
    R = _resolver(fam, type_backed_only=True)
    assert R.product_type("Z800093ZP009 ZC001", "WOOL", "MEN")[0] == ""   # 3 cardigans, 9 sweaters: 75%, under 80%


def test_a_fallback_type_is_warned_by_product(fam):
    from oc.draft import TYPE_FALLBACK_CHECK, _type_fallback_rows
    R = _resolver(fam, type_backed_only=True)
    R.product_type("Z800090ZP009 ZC001", "CARDIGAN", "MEN")
    (c,) = _type_fallback_rows(R)
    assert c["Check"] == TYPE_FALLBACK_CHECK and c["Detail"].startswith(f"1 NEW product(s): Z800090ZP009 ZC001: {CARDIGAN} (")
    assert _type_fallback_rows(_resolver(fam)) == []


def test_the_draft_warns_a_fallback_type_and_names_a_blank_one(fam):
    from oc.draft import TYPE_FALLBACK_CHECK
    docs = [dict(doc="9001", collection="X", gender="MEN", total_qty=2, net=200.0, currency="EUR", label="X",
                 lines=[_line(1, "Z800090", "ZP009", "ZC001", "CARDIGAN", "BLACK"),
                        _line(2, "Z800091", "ZP009", "ZC001", "LS POLO", "BLACK")])]
    rows, _, checks, _ = build(docs, dict(SI, type_backed_only=True), fam, _hist(), _tags())
    c = {c["Check"]: c for c in checks}
    assert c[TYPE_FALLBACK_CHECK]["Detail"].startswith(f"1 NEW product(s): Z800090ZP009 ZC001: {CARDIGAN} (")
    blank = c["Every NEW Type is in expected_tags.xlsx"]
    assert blank["Result"] == "FAIL" and "(blank) on 1 product(s):" in blank["Detail"] and "(Z800091ZP009 ZC001)" in blank["Detail"]



def test_the_last_word_alone_is_never_searched(fam):
    R = _resolver(fam, type_backed_only=True)
    assert R.product_type("Z800095ZP009 ZC001", "HEAVY CARDIGAN", "MEN")[0] == ""   # not 'Cardigan' alone


# ---- another fabric's product, disputes, the season prefix (review 2026-12-11-buyer-9) ----
SS_TEE, LS_TEE, BAG = "MEN CLOTHING T-SHIRTS SHORT SLEEVE", "MEN CLOTHING T-SHIRTS LONG SLEEVE", "MEN BAGS SHOPPER & TOTE BAGS"


@pytest.fixture
def sib(tmp_path):
    rows = [_product("1", "Z700001 SS T-Shirt in Black", SS_TEE, "Z700001ZP001 ZC001", "BLACK", "F/W 26",
                     "2026-01-01 10:00:00 +1100"),                                  # style Z700001, fabric ZP001
            _product("2", "Z700002 Tote Bag in Black", BAG, "Z700002ZP002 ZC001", "BLACK", "F/W 26",
                     "2026-01-01 10:00:00 +1100"),
            _product("3", "Z700003 Half-Zip in Black", SWEATER, "Z700003ZP003 ZC001", "BLACK", "F/W 26",
                     "2026-01-01 10:00:00 +1100"),
            _product("4", "Z700003 Half-Zip in Grey", POLO, "Z700003ZP003 ZC003", "GREY", "F/W 25",
                     "2025-01-01 10:00:00 +1100"),
            _product("5", "Old Wool Beanie in Black", "MEN ACCS HATS BEANIES", "K2S15Z700005ZP005 ZC001", "BLACK",
                     "F/W 24", "2024-01-01 10:00:00 +1100", status="Archived")]
    p = tmp_path / "sib.csv"
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CAT_COLS)
        w.writeheader()
        w.writerows(rows)
    return catm.load(str(p))


PREFIX = "[A-Z][0-9]S[0-9]{2}(?=[A-Z0-9]{12} )"


def test_another_fabric_s_product_whose_title_contradicts_the_line_gives_neither_type_nor_title(sib):
    R = _resolver(sib, type_backed_only=True)
    assert R.product_type("Z700001ZP009 ZC001", "LS T-SHIRT", "MEN")[0] == ""
    assert R.title("Z700001ZP009 ZC001", "LS T-SHIRT", "Black")[0] == "Ls T-shirt in Black"   # the class title-cased; title_spelling is the house pass
    assert R.product_type("Z700002ZP009 ZC001", "BELT BAG", "MEN")[0] == ""
    assert R.product_type("Z700001ZP009 ZC001", "SS T-SHIRT", "MEN")[0] == SS_TEE   # its title says the class
    off = _resolver(sib)
    assert off.product_type("Z700001ZP009 ZC001", "LS T-SHIRT", "MEN")[0] == SS_TEE   # off: as before
    assert off.title("Z700001ZP009 ZC001", "LS T-SHIRT", "Black")[0] == "Z700001 SS T-Shirt in Black"


def test_a_same_fabric_sibling_still_wins_whatever_its_title(sib):
    R = _resolver(sib, type_backed_only=True)
    assert R.product_type("Z700001ZP001 ZC009", "LS T-SHIRT", "MEN")[0] == SS_TEE


def test_siblings_that_disagree_leave_the_type_blank_under_backed_only(sib):
    from oc.draft import _type_dispute_rows
    R = _resolver(sib, type_backed_only=True, type_newest_season=True)
    t, src, why = R.product_type("Z700003ZP003 ZC009", "HALF-ZIP", "MEN")
    assert (t, src) == ("", "guess") and "left blank" in why
    assert "Z700003ZP003 ZC009: same style+fabric siblings carry" in _type_dispute_rows(R)[0]["Detail"]
    assert "left blank" in _type_dispute_rows(R)[0]["Detail"]
    assert _resolver(sib, type_newest_season=True).product_type("Z700003ZP003 ZC009", "HALF-ZIP", "MEN")[0] == SWEATER


def test_a_season_prefixed_catalog_code_is_read_without_its_prefix(sib):
    R = _resolver(sib, code_prefix=PREFIX)
    assert R.product_type("Z700005ZP005 ZC002", "BEANIE", "MEN")[0] == "MEN ACCS HATS BEANIES"
    assert [p["code"] for p in R.archived_matches("Z700005ZP005 ZC001")] == ["K2S15Z700005ZP005 ZC001"]
    assert _resolver(sib).product_type("Z700005ZP005 ZC002", "BEANIE", "MEN")[0] == ""
    assert _resolver(sib).archived_matches("Z700005ZP005 ZC001") == []
    assert R.bare("L700019ZP019 ZC001") == "L700019ZP019 ZC001"   # no prefix: kept


def test_a_new_line_that_is_an_archived_product_is_warned_and_stays_new(sib):
    from oc.draft import ARCHIVED_CHECK
    docs = [dict(doc="9001", collection="X", gender="MEN", total_qty=1, net=100.0, currency="EUR", label="X",
                 lines=[_line(1, "Z700005", "ZP005", "ZC001", "BEANIE", "BLACK")])]
    rows, _, checks, _ = build(docs, dict(SI, code_prefix=PREFIX), sib, _hist(), _tags())
    assert {r["Command"] for r in rows} == {"NEW"}
    (c,) = [c for c in checks if c["Check"] == ARCHIVED_CHECK]
    assert c["Detail"].startswith("1 NEW line(s) are ARCHIVED products: Z700005ZP005 ZC001 = archived "
                                  "K2S15Z700005ZP005 ZC001 'Old Wool Beanie in Black'")


def test_code_prefix_is_a_regular_expression():
    from oc import brand as brandm
    text = ("vendor: X\nadapter: otb\noc_label: MM\ncost_multiplier: 2\ncost_currency: EUR\nmargin_floor: 2\n"
            "sku_prefix:\n  S/S: ZXSS\n")
    with pytest.raises(brandm.BrandError, match="code_prefix is a regular expression"):
        brandm.from_text(text + "code_prefix: '[A-Z'\n", "t")


def test_a_past_po_product_of_another_fabric_gives_its_type_only_when_its_title_says_the_class(sib):
    from oc import history as histm
    rows = [dict(code="Z700008ZP001 ZC001", type=SS_TEE, season="F/W 25", title="Z700008 SS T-Shirt in Black")]
    hist = histm.History([("F/W 25", rows)])
    assert _resolver(sib, hist=hist, type_backed_only=True).product_type("Z700008ZP009 ZC001", "LS T-SHIRT", "MEN")[0] == ""
    assert _resolver(sib, hist=hist, type_backed_only=True).product_type(
        "Z700008ZP009 ZC001", "SS T-SHIRT", "MEN")[0] == SS_TEE
