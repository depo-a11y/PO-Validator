import os
from pathlib import Path

import pandas as pd

SHEET = Path(os.environ.get("EXPECTED_TAGS_PATH", Path(__file__).resolve().parent / "expected_tags.xlsx"))


def test_every_type_appears_in_its_own_tags():
    df = pd.read_excel(SHEET)
    df = df[df["Type"].notna() & df["Tags"].notna()]
    misaligned = [
        (i + 2, row.Type, row.Tags)
        for i, row in df.iterrows()
        if row.Type.strip() not in {t.strip() for t in row.Tags.split(",")}
    ]
    assert not misaligned


def test_unisex_accs_perfumes_is_a_valid_type():
    types = set(pd.read_excel(SHEET)["Type"].dropna().str.strip())
    assert "UNISEX ACCS PERFUMES" in types
