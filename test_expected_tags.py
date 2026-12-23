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
    for w in ("MINI", "MIDI", "MAXI", "GOWNS", "PRINTED", "DENIM", "COCKTAIL", "SUMMER"):
        shearling = [t.replace("COATS", "DRESSES").replace("SHEARLING", w) for t in tags["WOMEN CLOTHING COATS SHEARLING"]]
        assert tags[f"WOMEN CLOTHING DRESSES {w}"] == shearling


def test_knit_dresses_are_tagged_like_cardigans():
    tags = {r.Type: [t.strip() for t in r.Tags.split(",")] for r in load().itertuples()}
    cardigans = [t.replace("CARDIGANS", "DRESSES") for t in tags["WOMEN CLOTHING KNITWEARS CARDIGANS"]]
    assert tags["WOMEN CLOTHING KNITWEARS DRESSES"] == cardigans
