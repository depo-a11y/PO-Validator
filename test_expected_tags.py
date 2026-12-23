import os
from pathlib import Path

import pandas as pd

SHEET = Path(os.environ.get("EXPECTED_TAGS_PATH", Path(__file__).resolve().parent / "expected_tags.xlsx"))

# Their Tags cells hold #REF! on main (pandas reads NaN); pre-existing, not fixed here.
KNOWN_BROKEN = {"UNISEX ACCS TECH", "UNISEX ACCS TOYS", "UNISEX ACCS UMBRELLAS"}


def load():
    df = pd.read_excel(SHEET)
    df["Type"] = df["Type"].fillna("").astype(str).str.strip()
    df["Tags"] = df["Tags"].fillna("").astype(str).str.strip()
    return df[(df["Type"] != "") | (df["Tags"] != "")]


def test_no_tags_without_a_type():
    df = load()
    assert [i + 2 for i in df.index[df["Type"] == ""]] == []


def test_only_known_broken_types_lack_tags():
    df = load()
    assert set(df.loc[(df["Type"] != "") & (df["Tags"] == ""), "Type"]) == KNOWN_BROKEN


def test_every_type_appears_in_its_own_tags():
    df = load()
    df = df[(df["Type"] != "") & (df["Tags"] != "")]
    misaligned = [
        (i + 2, row.Type, row.Tags)
        for i, row in df.iterrows()
        if row.Type not in {t.strip() for t in row.Tags.split(",")}
    ]
    assert not misaligned


def test_unisex_accs_perfumes_is_a_valid_type():
    assert "UNISEX ACCS PERFUMES" in set(load()["Type"])


def test_bucket_hats_are_tagged_like_caps():
    tags = {r.Type: {t.strip() for t in r.Tags.split(",")} for r in load().itertuples()}
    for g in ("MEN", "WOMEN"):
        caps = {t.replace("CAPS", "BUCKET") for t in tags[f"{g} ACCS HATS CAPS"]}
        assert tags[f"{g} ACCS HATS BUCKET"] == caps


def test_dress_subtypes_are_tagged_like_coats_subtypes():
    tags = {r.Type: [t.strip() for t in r.Tags.split(",")] for r in load().itertuples()}
    for w in ("MINI", "MIDI", "MAXI", "GOWNS", "PRINTED", "DENIM", "COCKTAIL", "SUMMER", "KNIT"):
        shearling = [t.replace("COATS", "DRESSES").replace("SHEARLING", w) for t in tags["WOMEN CLOTHING COATS SHEARLING"]]
        assert tags[f"WOMEN CLOTHING DRESSES {w}"] == shearling


def test_knit_dresses_are_no_longer_a_knitwears_type():
    assert "WOMEN CLOTHING KNITWEARS DRESSES" not in set(load()["Type"])


BOOTS = {"WOMEN": ["HEELED", "ANKLE", "COMBAT", "CHELSEA", "KNEE-HIGH", "COWBOY"], "MEN": ["ANKLE", "LACE-UP", "CHELSEA"]}


def test_boot_subtypes_follow_their_boots_row_tagged_like_the_dress_subtypes():
    df = load()
    types = list(df["Type"])
    tags = {r.Type: [t.strip() for t in r.Tags.split(",")] for r in df.itertuples()}
    for g, subs in BOOTS.items():
        i = types.index(f"{g} SHOES BOOTS")
        assert types[i + 1:i + 1 + len(subs)] == [f"{g} SHOES BOOTS {w}" for w in subs]
        for w in subs:
            assert tags[f"{g} SHOES BOOTS {w}"] == ["NEW", g, f"{g} SHOES", f"{g} SHOES BOOTS", f"{g} SHOES BOOTS {w}",
                                                   "SHOES", w, "BOOTS", "FF", f"gender: {g.lower()}"]


WOMEN_SHOE_SUBTYPES = {"WOMEN SHOES PUMPS": [("HEELS", "HIGH"), ("HEELS", "MID"), ("HEELS", "KITTEN"), (None, "MULES"),
                                             (None, "SLINGBACKS")],
                       "WOMEN SHOES SANDALS": [("SANDALS", "FLAT"), ("SANDALS", "HEELED"), ("SANDALS", "THONG")]}


def test_womens_shoe_types_follow_their_anchor_tagged_like_mary_jane_or_the_boot_subtypes():
    df = load()
    types = list(df["Type"])
    tags = {r.Type: [t.strip() for t in r.Tags.split(",")] for r in df.itertuples()}
    assert tags["WOMEN SHOES MARY JANE"] == ["NEW", "WOMEN", "WOMEN SHOES", "WOMEN SHOES MARY JANE", "SHOES", "MARY JANE",
                                             "FF", "gender: women"]
    for anchor, subs in WOMEN_SHOE_SUBTYPES.items():
        names = [f"WOMEN SHOES {p} {w}" if p else f"WOMEN SHOES {w}" for p, w in subs]
        i = types.index(anchor)
        assert types[i + 1:i + 1 + len(names)] == names
        for (p, w), t in zip(subs, names):
            mid = [f"WOMEN SHOES {p}", t, "SHOES", w, p] if p else [t, "SHOES", w]
            assert tags[t] == ["NEW", "WOMEN", "WOMEN SHOES", *mid, "FF", "gender: women"]
