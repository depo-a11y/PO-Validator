"""A general Type the store has split ('WOMEN SHOES BOOTS' once 'WOMEN SHOES BOOTS ANKLE' is registered) is never
written on a NEW line: not from a live or archived sibling, a past PO, the family vote, a title match or a brand
table. A subtype a sibling carries is taken; nothing else is guessed, and the cell is blank with the old Type named.
Synthetic catalog and past POs, no real data."""
import csv

import pytest

from oc import catalog as catm, history as histm
from oc.draft import build
from oc.resolve import RESORTED, Resolver, split_types
from test_oc_draft_brand_rules import SI, _line, _product
from test_oc_tool import CAT_COLS, _hist, _tags

BOOTS, ANKLE, HEELED = "WOMEN SHOES BOOTS", "WOMEN SHOES BOOTS ANKLE", "WOMEN SHOES BOOTS HEELED"
DRESS, MIDI, PUMPS, SLING = ("WOMEN CLOTHING DRESSES", "WOMEN CLOTHING DRESSES MIDI", "WOMEN SHOES PUMPS",
                             "WOMEN SHOES SLINGBACKS")
HOODIE, SNEAKER = "WOMEN CLOTHING HOODIES", "WOMEN SHOES SNEAKERS"
NEW = "Z600001ZP001 ZC009"          # style Z600001, fabric ZP001, a colour nothing carries
DATE = "2026-01-01 10:00:00 +1100"


def _cat(tmp_path, *products):
    """products: (code, Type) or (code, Type, status) or (code, Type, status, title)."""
    p = tmp_path / "cat.csv"
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CAT_COLS)
        w.writeheader()
        for i, (code, ptype, *rest) in enumerate(products):
            status, title = (list(rest) + ["Active", f"Test Item {i} in Black"][len(rest):])[:2]
            w.writerow(_product(str(100 + i), title, ptype, code, "BLACK", "F/W 26", DATE, status=status))
    return catm.load(str(p))


def _past(*rows):
    """A past season's PO rows: (code, Type) or (code, Type, size)."""
    return histm.History([("S/S 25", [dict(season="S/S 25", code=code, type=ptype, title="Test Past in Black",
                                           size=(size or ["M"])[0]) for code, ptype, *size in rows])])


def _R(tmp_path, products=(), past=(), tags=None, **brand):
    return Resolver(dict(SI, default_gender="WOMEN", **brand), _cat(tmp_path, *products), _past(*past), tags or _tags())


def _type(R, code=NEW, pclass="ITEM", gender="WOMEN"):
    return R.product_type(code, pclass, gender)


def test_the_split_families_come_from_the_registered_types():
    assert {BOOTS, DRESS, "MEN SHOES BOOTS", "WOMEN SHOES SANDALS"} <= split_types(_tags())
    assert split_types(["WOMEN CLOTHING SKIRTS", "WOMEN CLOTHING SKIRTS MIDI", "WOMEN CLOTHING HOODIES",
                        "WOMEN CLOTHING HOODIESLEEVES", "MEN CLOTHING SKIRTS"]) == {"WOMEN CLOTHING SKIRTS"}
    assert "WOMEN CLOTHING T-SHIRTS SHORT SLEEVE" not in split_types(_tags())
    assert RESORTED <= set(_tags()) and not RESORTED & split_types(_tags())


def test_a_type_splits_when_its_first_subtype_is_registered(tmp_path):
    old = _tags()
    assert _type(_R(tmp_path, [("Z600001ZP001 ZC001", HOODIE)], tags=old))[0] == HOODIE
    new = [*old, HOODIE + " OXFORD"]
    assert _type(_R(tmp_path, [("Z600001ZP001 ZC001", HOODIE)], tags=new))[0] == ""


def test_a_retyped_live_sibling_gives_its_subtype(tmp_path):
    t, src, why = _type(_R(tmp_path, [("Z600001ZP001 ZC001", ANKLE)], past=[("Z600001ZP001 ZC002", BOOTS)]))
    assert (t, src) == (ANKLE, "catalog") and "same style+fabric" in why


@pytest.mark.parametrize("status", ["Active", "Archived"])
def test_a_sibling_still_on_the_old_type_leaves_it_blank(tmp_path, status):
    R = _R(tmp_path, [("Z600001ZP001 ZC001", BOOTS, status)])
    t, src, why = _type(R)
    assert (t, src) == ("", "guess")
    assert BOOTS in why and "ANKLE, CHELSEA" in why and "Test Item 0 in Black" in why
    assert R.type_was[NEW] == BOOTS and R.type_fallbacks == []


def test_a_past_po_on_the_old_type_leaves_it_blank(tmp_path):
    t, src, why = _type(_R(tmp_path, past=[("Z600001ZP001 ZC001", DRESS)]))
    assert (t, src) == ("", "guess") and DRESS in why and "MAXI, MIDI, MINI" in why and "S/S 25 PO" in why


def test_old_and_new_siblings_do_not_disagree(tmp_path):
    pair = [("Z600001ZP001 ZC001", BOOTS), ("Z600001ZP001 ZC002", ANKLE, "Archived")]
    for strict in (False, True):
        R = _R(tmp_path, pair, type_backed_only=strict)
        assert _type(R)[0] == ANKLE and R.type_disputes == []
    R = _R(tmp_path, [*pair, ("Z600001ZP001 ZC003", HEELED)], type_backed_only=True)
    assert _type(R)[0] == "" and R.type_disputes[0][2] == [ANKLE, HEELED]   # two subtypes still do


def test_an_old_type_is_passed_over_for_a_subtype_further_out(tmp_path):
    products = [("Z600001ZP001 ZC001", BOOTS, "Archived"), ("Z600001ZP002 ZC001", HEELED)]
    t, src, why = _type(_R(tmp_path, products))
    assert (t, src) == (HEELED, "catalog") and "same style" in why


def test_what_follows_an_old_type_must_be_of_its_family(tmp_path):
    """An archived boot, then a same-style hoodie or a family of sneakers: not evidence for a dress or for a boot."""
    assert _type(_R(tmp_path, [("Z600001ZP001 ZC001", BOOTS, "Archived"), ("Z600001ZP002 ZC001", HOODIE)]))[0] == ""
    assert _type(_R(tmp_path, [("Z600001ZP001 ZC001", DRESS), ("Z600001ZP002 ZC001", HOODIE)]))[0] == ""
    assert _type(_R(tmp_path, [("Z600001ZP001 ZC001", BOOTS), ("Z600001ZP002 ZC001", "MEN SHOES BOOTS ANKLE")]))[0] == ""


def test_the_family_vote_never_gives_an_old_type_and_keeps_counting_it(tmp_path):
    boots = [(f"Z60000{i}ZP001 ZC001", BOOTS) for i in range(2, 6)]
    t, _, why = _type(_R(tmp_path, boots))
    assert t == "" and BOOTS in why and "style family Z6000" in why
    # 2 sneakers and 2 old boots: sneakers are half the family, not all of it
    assert _type(_R(tmp_path, boots[:2] + [("Z600007ZP001 ZC001", SNEAKER), ("Z600008ZP001 ZC001", SNEAKER)]))[0] == ""
    assert _type(_R(tmp_path, [(f"Z60000{i}ZP001 ZC001", SNEAKER) for i in range(2, 6)]))[0] == SNEAKER   # as before


def test_the_family_vote_never_picks_a_subtype(tmp_path):
    """A style family is what a brand calls all its dresses, so its MIDIs say 'a dress', not 'a midi' (leave-one-out
    over the live brands, 2026-12-24: as often wrong as right)."""
    R = _R(tmp_path, [(f"Z60000{i}ZP001 ZC001", MIDI) for i in range(2, 6)],
           product_class_types={"MAXI DRESS": "CLOTHING DRESSES MAXI"})
    t, src, why = _type(R)
    assert (t, src) == ("", "guess") and MIDI in why and "style family Z6000" in why and "MAXI, MIDI, MINI" in why
    assert R.type_was[NEW] == DRESS   # its SKU prefix and size run
    assert _type(R, pclass="MAXI DRESS")[0] == DRESS + " MAXI"   # the brand table still answers


def test_an_old_type_ranked_below_the_sibling_taken_changes_nothing(tmp_path):
    products = [("Z600001ZP001 ZC001", HOODIE), ("Z600001ZP001 ZC002", DRESS, "Archived")]
    R = _R(tmp_path, products)
    assert _type(R)[:2] == (HOODIE, "catalog") and not R.type_was


def test_a_title_match_never_gives_an_old_type(tmp_path):
    fam = [(f"Z60000{i}ZP001 ZC001", BOOTS, "Active", f"Test Boot {i} in Black") for i in range(2, 6)]
    t, _, why = _type(_R(tmp_path, fam, type_backed_only=True), pclass="BOOT")
    assert t == "" and BOOTS in why


def test_a_brand_table_never_gives_an_old_type(tmp_path):
    R = _R(tmp_path, product_class_types={"DRESS": "CLOTHING DRESSES", "MIDI DRESS": "CLOTHING DRESSES MIDI",
                                         "BOOT": ["SHOES BOOTS", "SHOES BOOTS ANKLE"], "HOODIE": "CLOTHING HOODIES"})
    t, src, why = _type(R, pclass="DRESS")
    assert (t, src) == ("", "guess") and DRESS in why and "product class 'DRESS'" in why
    assert _type(R, pclass="MIDI DRESS")[0] == MIDI
    assert _type(R, pclass="BOOT")[0] == ANKLE    # a list goes on to its next Type
    assert _type(R, pclass="HOODIE")[0] == HOODIE
    assert _type(R, pclass="ITEM")[2] == "no Type for product class 'ITEM'"   # nothing left over from the call before


def test_a_table_may_name_the_subtype_an_old_sibling_cannot(tmp_path):
    R = _R(tmp_path, [("Z600001ZP001 ZC001", DRESS, "Archived")], product_class_types={
        "MIDI DRESS": "CLOTHING DRESSES MIDI", "HOODIE": "CLOTHING HOODIES"})
    assert _type(R, pclass="MIDI DRESS")[0] == MIDI
    assert _type(R, pclass="HOODIE")[0] == ""   # the table and the sibling name two different things


def test_a_resorted_type_counts_from_a_live_product_only(tmp_path):
    """PUMPS and FLATS kept their names when their products were sorted again: only a product still on sale under
    the name says it was looked at."""
    sib = "Z600001ZP001 ZC001"
    assert _type(_R(tmp_path, [(sib, PUMPS)]))[0] == PUMPS
    t, _, why = _type(_R(tmp_path, [(sib, PUMPS, "Archived")]))
    assert t == "" and PUMPS in why and "sorted again" in why
    assert _type(_R(tmp_path, past=[(sib, PUMPS)]))[0] == ""
    assert _type(_R(tmp_path, [(sib, PUMPS, "Archived"), ("Z600001ZP002 ZC001", SLING)]))[0] == SLING
    vote = [(f"Z60000{i}ZP001 ZC001", PUMPS, "Archived") for i in range(2, 6)]
    assert _type(_R(tmp_path, vote))[0] == ""
    assert _type(_R(tmp_path, [*vote, ("Z600007ZP001 ZC001", PUMPS)]))[0] == PUMPS
    assert _type(_R(tmp_path, product_class_types={"PUMP": "SHOES PUMPS"}), pclass="PUMP")[0] == PUMPS


def test_types_outside_the_split_families_are_as_before(tmp_path):
    for products, past, want in (
            ([("Z600001ZP001 ZC001", HOODIE, "Archived")], (), (HOODIE, "catalog")),
            ([], [("Z600001ZP001 ZC001", SNEAKER)], (SNEAKER, "history")),
            ([("Z600001ZP001 ZC001", "WOMEN SHOES LOAFERS", "Archived")], (), ("WOMEN SHOES LOAFERS", "catalog"))):
        R = _R(tmp_path, products, past)
        assert _type(R)[:2] == want and not R.type_was


def test_sizes_come_from_the_whole_family_whatever_the_type_cell(tmp_path):
    """The size run a boot took when it was typed BOOTS: past boots on the old Type count for a subtype and a blank."""
    past = [(f"Z59000{i}ZP001 ZC001", BOOTS, s) for i in range(2) for s in ("36", "37", "38", "39")]
    R = _R(tmp_path, past=past)
    for ptype in (BOOTS, ANKLE):
        assert R.size_run(NEW, {"37": 1}, ptype)[0] == ["36", "37", "38", "39"]
    R.type_was[NEW] = BOOTS
    assert R.size_run(NEW, {"37": 1}, "")[0] == ["36", "37", "38", "39"]
    assert R.size_run("Z600002ZP001 ZC001", {"37": 1}, "")[0] == ["37"]
    assert R.size_run(NEW, {"37": 1}, "WOMEN SHOES SANDALS FLAT")[0] == ["37"]


def test_the_draft_leaves_the_type_blank_names_it_and_keeps_the_sku_prefix(tmp_path):
    line = dict(_line(1, "Z600001", "ZP001", "ZC009", "ITEM", "BLACK"))
    docs = [dict(doc="9001", collection="X", gender="WOMEN", total_qty=1, net=100.0, currency="EUR", label="X",
                 lines=[line])]
    brand = dict(SI, default_gender="MEN", sku_prefix={"F/W": {"MEN": "ZMFW", "WOMEN": "ZWFW", "UNISEX": "ZUFW"},
                                                       "S/S": {"MEN": "ZMSS", "WOMEN": "ZWSS", "UNISEX": "ZUSS"}})
    rows, why, checks, _ = build(docs, brand, _cat(tmp_path, ("Z600001ZP001 ZC001", BOOTS)), _hist(), _tags())
    assert {r["Type"] for r in rows} == {""} and all(r["Variant SKU"].startswith("ZW") for r in rows)
    (c,) = [c for c in checks if c["Check"] == "NEW Type left blank: the store split or re-sorted it"]
    assert c["Result"] == "WARN" and NEW in c["Detail"] and BOOTS in c["Detail"]
