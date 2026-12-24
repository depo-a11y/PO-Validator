"""Characterisation of the gate lifted out of app.py (validator_core)."""
import pandas as pd
import pytest

import validator_core as core


def _sheet(**over):
    row = {"Command": "NEW", "Title": "Tabi Ballerina in Black", "Vendor": "MAISON MARGIELA",
           "Type": "WOMEN SHOES BALLERINAS", "Body HTML": "<p>Composition: leather</p>", "Status": "Active",
           "Published": False, "Option1 Name": "Colour", "Option1 Value": "BLACK", "Option2 Name": "Size",
           "Option2 Value": "38", "Variant SKU": "ZXSS27001", "Variant Price": 400, "Variant Compare At Price": 400,
           "Variant Cost": 150.0, "Metafield: my_fields.manufacture_code": "S99WZ0004P0004 T0004",
           "Metafield: custom.product_season [single_line_text_field]": "S/S 27",
           "Metafield: custom.new_sale [single_line_text_field]": "NEW",
           "Variant Metafield: Variant.cost_price [single_line_text_field]": "EUR 100",
           "Metafield: title_tag [string]": "MAISON MARGIELA - Tabi Ballerina in Black |MARAIS"}
    row.update(over)
    return pd.DataFrame([row])


def test_run_gate_clean_sheet():
    df, errors, _ = core.run_gate(_sheet(), typo_check=False)
    assert errors == []
    r = df.iloc[0]
    assert r["Variant Barcode"] == "ZXSS27001"
    assert r["Metafield: custom.brand_color_id [single_line_text_field]"] == "T0004"
    assert r["Metafield: custom.size_scale [single_line_text_field]"] == "WOMEN SHOES EUROPE"
    assert r["Metafield: custom.local_market_price [single_line_text_field]"] == pytest.approx(540.0)
    assert r["Tags"].endswith("MAISON MARGIELA, S/S 27") and r["Tags"].startswith("NEW, WOMEN")
    assert r["Metafield: custom.sub_category [single_line_text_field]"] == "BALLERINAS"


def test_low_margin_is_an_error_not_a_stop():
    _, errors, _ = core.run_gate(_sheet(**{"Variant Price": 320}), typo_check=False)
    assert errors and errors[0]["Type"] == "LOW MARGIN" and errors[0]["Details"] == "2.13x"


@pytest.mark.parametrize("over,needle", [
    ({"Type": "WOMEN SHOES TABI"}, "INVALID PRODUCT TYPE"),
    ({"Metafield: my_fields.manufacture_code": "S99WZ0004P0004"}, "Brand Color ID"),
    ({"Variant Metafield: Variant.cost_price [single_line_text_field]": "100 EUR"}, "Cost currency"),
    ({"Title": ""}, "empty mandatory"),
])
def test_hard_stops(over, needle):
    with pytest.raises(core.ValidationStop) as e:
        core.run_gate(_sheet(**over), typo_check=False)
    assert needle.lower() in str(e.value).lower()


def test_duplicate_skus_stop():
    df = pd.concat([_sheet(), _sheet(**{"Option2 Value": "39"})], ignore_index=True)
    with pytest.raises(core.ValidationStop):
        core.run_gate(df, typo_check=False)


def test_invalid_merge_commands():
    assert core.invalid_merge_commands(pd.DataFrame({"Command": ["MERGE", "merge"]})) == []
    assert core.invalid_merge_commands(pd.DataFrame({"Command": ["MERGE", "NEW"]})) == ["NEW"]


def test_app_still_imports(monkeypatch):
    import importlib
    import sys
    sys.modules.pop("app", None)
    app = importlib.import_module("app")
    assert app.columns_in_order == core.COLUMNS_IN_ORDER
    assert app.assign_size_scale is core.assign_size_scale
    assert app.split_t is core.split_t  # test_sub_category.py (from main) tests app.split_t: it must be the gate's


@pytest.mark.parametrize("ptype,sub", [
    ("MEN ACCS WALLETS & POUCHES", "WALLETS & POUCHES"),
    ("MEN CLOTHING T-SHIRTS SHORT SLEEVE", "T-SHIRTS SHORT SLEEVE"),
    ("WOMEN CLOTHING JEANS HIGH WAISTED JEANS", "JEANS HIGH WAISTED JEANS"),
    ("WOMEN SHOES BALLERINAS", "BALLERINAS"),
])
def test_sub_category_is_the_whole_remainder(ptype, sub):
    df = core.run_transformations(_sheet(Type=ptype))
    r = df.iloc[0]
    assert (r["Metafield: custom.gender [single_line_text_field]"], r["Metafield: custom.category [single_line_text_field]"],
            r["Metafield: custom.sub_category [single_line_text_field]"]) == (ptype.split()[0], ptype.split()[1], sub)


SUB, SCALE = "Metafield: custom.sub_category [single_line_text_field]", "Metafield: custom.size_scale [single_line_text_field]"


@pytest.mark.parametrize("ptype, sub", [
    ("WOMEN CLOTHING DRESSES MIDI", "DRESSES"), ("WOMEN CLOTHING DRESSES", "DRESSES"),
    ("MEN SHOES BOOTS LACE-UP", "BOOTS"), ("WOMEN SHOES BOOTS KNEE-HIGH", "BOOTS"),
    ("WOMEN SHOES SANDALS THONG", "SANDALS"), ("WOMEN SHOES HEELS HIGH", "HEELS HIGH"),
    ("WOMEN ACCS HATS BUCKET", "HATS BUCKET"), ("WOMEN SHOES MULES", "MULES")])
def test_a_subtype_of_a_split_family_sends_farfetch_the_general_word(ptype, sub):
    """Farfetch gets the word its live dresses, boots and sandals already carry (Colwyn 2026-12-24: "Keep general");
    Type and tags stay specific."""
    r = core.run_transformations(_sheet(Type=ptype)).iloc[0]
    assert (r[SUB], r["Type"]) == (sub, ptype) and ptype in r["Tags"].split(", ")


def test_the_sub_category_follows_the_registered_types_not_a_list():
    skirt = "WOMEN CLOTHING SKIRTS"
    assert core.sub_category(skirt + " MIDI", {skirt, skirt + " MIDI"}) == "SKIRTS"
    assert core.sub_category(skirt + " MIDI", {skirt + " MIDI"}) == "SKIRTS MIDI"
    assert core.sub_category(skirt + "UITS", {skirt, skirt + " MIDI"}) == "SKIRTSUITS"
    assert core.sub_category(skirt + " MIDI SLIT", {skirt, skirt + " MIDI", skirt + " MIDI SLIT"}) == "SKIRTS"
    assert core.sub_category("WOMEN SHOES MULES", {"WOMEN SHOES", "WOMEN SHOES MULES"}) == "MULES"
    assert core.sub_category("WOMEN SHOES", {"WOMEN SHOES", "WOMEN SHOES MULES"}) == ""


def test_every_other_type_keeps_the_whole_remainder_and_every_size_scale_is_the_types_own():
    """The size scale reads the whole Type ('DRESSES DENIM' is on the jeans scale), whatever Farfetch is sent."""
    tags = [t for t in core.load_tag_lookup(core.EXPECTED_TAGS) if len(str(t).split()) > 2]
    sizes = ["OS", "XS", "M", "XXL", "3", "7.5", "12", "25", "27", "30", "34", "38", "40", "42", "46", "52", "85", "TU"]
    df = core.run_transformations(pd.concat([_sheet(**{"Type": t, "Option2 Value": s}) for t in tags for s in sizes],
                                            ignore_index=True))
    cut = set()
    for _, r in df.iterrows():
        gender, category, whole = core.split_t(r["Type"])
        assert r[SCALE] == core.assign_size_scale({**r, SUB: whole}), r["Type"]
        if r[SUB] != whole:
            cut.add(r["Type"])
            assert whole.startswith(r[SUB] + " ") and f"{gender} {category} {r[SUB]}" in core.split_types(tags)
    assert cut == {t for t in tags for g in core.split_types(tags) if t.startswith(g + " ")} and len(cut) == 21
    denim = df[(df["Type"] == "WOMEN CLOTHING DRESSES DENIM") & (df["Option2 Value"] == "38")].iloc[0]
    assert (denim[SUB], denim[SCALE]) == ("DRESSES", "WOMEN'S JEANS")


def test_run_gate_leaves_vendors_to_the_caller():
    """app.py and oc finalize run vendor_check; the gate's own fixed list is gone (tests/test_oc_vendors.py)."""
    core.run_gate(_sheet(Vendor="Maison Margiela"), typo_check=False)
    assert not hasattr(core, "APPROVED_VENDORS") and not hasattr(core, "validate_vendors")
