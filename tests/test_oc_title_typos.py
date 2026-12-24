"""Suspect words of a NEW title, named on the draft and never corrected (Colwyn 2026-12-24: "will we have spell check
for the oc to transfer?"). The checker and its word lists are finalize's own (typo_check.py). Synthetic data."""
import typo_check
from oc.draft import build
from oc.housestyle import TITLE_TYPO_CHECK
from oc.poxlsx import CODE
from test_oc_draft_brand_rules import SI, _line
from test_oc_split_types import _cat
from test_oc_tool import _hist, _tags

SNEAKER = "WOMEN SHOES SNEAKERS"


def _draft(tmp_path, *lines, products=(), **brand):
    docs = [dict(doc="9001", collection="X", gender="WOMEN", total_qty=len(lines), net=100.0 * len(lines),
                 currency="EUR", label="X", lines=[dict(l) for l in lines])]
    rows, review, checks, _ = build(docs, dict(SI, colour_name_from_oc=True, **brand), _cat(tmp_path, *products), _hist(), _tags())
    return rows, review, {c["Check"]: c for c in checks}


TONGS = _line(1, "Z600001", "ZP001", "ZC001", "WEDGE TONGS", "BLACK")
TONGUE = _line(2, "Z600002", "ZP001", "ZC001", "TONGUE SNEAKER", "BLACK")


def test_a_new_title_s_suspect_is_named_once_and_left_as_it_is(tmp_path):
    two = dict(TONGS, sizes={"M": 1, "L": 1}, qty=2)
    rows, review, checks = _draft(tmp_path, two, TONGUE)
    assert {r["Title"] for r in rows if r[CODE].startswith("Z600001")} == {"Wedge Tongs in Black"}   # not corrected
    c = checks[TITLE_TYPO_CHECK]
    assert c["Result"] == "WARN" and c["Detail"].startswith("1 NEW title(s)")
    assert c["Detail"].count("Z600001ZP001 ZC001") == 1   # one line per product, two sizes
    assert "'Tongs'" in c["Detail"] and "'thongs'" in c["Detail"] and "Z600002" not in c["Detail"]
    titles = [r for r in review if r["Column"] == "Title"]
    assert [("spelling?" in str(r), "Tongs" in str(r)) for r in titles] == [(True, True)] * 2 + [(False, False)]


def test_a_title_the_catalog_backs_turns_amber(tmp_path):
    sib = [("Z600001ZP001 ZC002", SNEAKER, "Active", "Wedge Tongs in White")]
    _, review, _ = _draft(tmp_path, TONGS, products=sib)
    _, clean, _ = _draft(tmp_path, TONGS, products=[(*sib[0][:3], "Wedge Mules in White")])
    source = lambda rs: {r["Source"] for r in rs if r["Column"] == "Title"}
    assert source(review) == {"rule"} and source(clean) == {"catalog"}


def test_a_catalog_spelling_slip_is_named_too(tmp_path):
    _, _, checks = _draft(tmp_path, _line(1, "Z600001", "ZP001", "ZC001", "CALFKSIN SNEEAKER", "BLACK"))
    assert "'Calfksin'" in checks[TITLE_TYPO_CHECK]["Detail"] and "'Sneeaker'" in checks[TITLE_TYPO_CHECK]["Detail"]


def test_clean_titles_give_no_row_and_the_brand_s_own_spelling_is_applied_first(tmp_path):
    assert TITLE_TYPO_CHECK not in _draft(tmp_path, TONGUE)[2]
    rows, _, checks = _draft(tmp_path, TONGS, title_spelling={"Tongs": "Thongs"})
    assert rows[0]["Title"] == "Wedge Thongs in Black" and TITLE_TYPO_CHECK not in checks


def test_a_live_title_is_not_checked(tmp_path):
    rows, _, checks = _draft(tmp_path, TONGS, products=[("Z600001ZP001 ZC001", SNEAKER, "Active", "Wedge Tongs in Black")])
    assert rows[0]["Command"] == "MERGE" and rows[0]["Title"] == "Wedge Tongs in Black" and TITLE_TYPO_CHECK not in checks


def test_no_vocabulary_is_said_not_passed_over(tmp_path, monkeypatch):
    def gone():
        raise FileNotFoundError("typo_vocab.json is missing")
    monkeypatch.setattr(typo_check, "default_checker", gone)
    c = _draft(tmp_path, TONGS)[2][TITLE_TYPO_CHECK]
    assert c["Result"] == "WARN" and "not checked" in c["Detail"]
