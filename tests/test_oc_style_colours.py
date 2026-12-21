"""colour_codes_by_style and colour_codes_unsure: a printed colour whose store code differs by style. Synthetic data only.

A brand's store can code one printed colour differently on some styles (BLACK is BK on most, BW on some sneakers). A
per-style line joins a re-bought style to its live code; an unsure colour on a new style of a kind is left to a person
as a FLAG row rather than guessed."""
import pytest

from oc import brand as brandm
from oc.draft import oc_lines

import test_oc_flag as tf

LIVE = (("1", "Test Tee in Black", "ZZ01 BK", "BLACK"), ("2", "Test Runner in Black", "ZZ7FW1 BW", "BLACK"),
        ("3", "Test Runner in Black", "ZZ7FW2 BK", "BLACK"), ("4", "Test Hoodie in Dark Grey", "ZZ05 DKGR", "GREY"))
UNSURE = [dict(style="ZZ?FW*", colours=["Black"])]


def _brand(**kw):
    return tf._brand(**dict(dict(colour_codes={"Black": "BK", "DK.GRAY": "DG"}), **kw))


def _rows(tmp_path, brand, *lines):
    rows, _, _, _ = tf.build(tf._docs(*lines), brand, tf._cat(tmp_path, LIVE), tf.base._hist(), tf.base._tags())
    return {(r[tf.CODE], r["Command"]) for r in rows}


def test_a_styles_own_colour_code_wins_over_colour_codes(tmp_path):
    b = _brand(colour_codes_by_style={"ZZ7FW1": {"black": "BW"}, "zz05": {"dk.gray": "DKGR"}})
    assert _rows(tmp_path, b, ("ZZ7FW1", "BLACK"), ("ZZ05", "DK.GRAY"), ("ZZ01", "BLACK")) == {
        ("ZZ7FW1 BW", "MERGE"), ("ZZ05 DKGR", "MERGE"), ("ZZ01 BK", "MERGE")}


def test_without_its_style_line_the_colour_codes_guess_drafts_a_new_duplicate(tmp_path):
    assert _rows(tmp_path, _brand(), ("ZZ7FW1", "BLACK")) == {("ZZ7FW1 BK", "NEW")}


def test_an_unsure_colour_on_a_new_style_of_that_kind_is_a_flag_row_naming_the_rule(tmp_path):
    b = _brand(colour_codes_unsure=UNSURE)
    rows, _, _, _ = tf.build(tf._docs(("ZZ9FW3", "BLACK")), b, tf._cat(tmp_path, LIVE), tf.base._hist(), tf.base._tags())
    assert {r["Command"] for r in rows} == {"FLAG"}
    assert all("colour_codes_unsure leaves to a person" in r[tf.FLAG_COL] for r in rows)


def test_an_unsure_colour_keeps_its_style_line_and_other_colours_and_styles_keep_colour_codes(tmp_path):
    b = _brand(colour_codes_unsure=UNSURE, colour_codes_by_style={"ZZ7FW2": {"BLACK": "BK"}},
               colour_codes={"Black": "BK", "White": "WH"})
    assert _rows(tmp_path, b, ("ZZ7FW2", "BLACK"), ("ZZ01", "BLACK"), ("ZZ8FW4", "WHITE")) == {
        ("ZZ7FW2 BK", "MERGE"), ("ZZ01 BK", "MERGE"), ("ZZ8FW4 WH", "NEW")}


def test_an_unsure_colour_still_joins_by_join_key_alt_when_that_code_is_live(tmp_path):
    b = _brand(colour_codes_unsure=UNSURE, join_key_alt="{style} {colour}")
    lines = oc_lines(tf._docs(("ZZ7FW1", "BW")), b)
    assert lines[0]["unmapped"] == "BW"
    b2 = _brand(colour_codes_unsure=[dict(style="ZZ?FW*", colours=["BW"])], join_key_alt="{style} {colour}",
                colour_codes={"BW": "XX"})
    assert _rows(tmp_path, b2, ("ZZ7FW1", "BW")) == {("ZZ7FW1 BW", "MERGE")}


def test_the_unsure_glob_matches_the_whole_style_never_a_part_of_it():
    b = _brand(colour_codes_unsure=[dict(style="zz?fw*", colours=["Black"])])
    assert brandm.colour_code_of(b, "ZZ7FW9", "black") is None
    assert brandm.colour_code_of(b, "AZZ7FW9", "black") == "BK"
    assert brandm.colour_code_of(b, "ZZ77FW9", "black") == "BK"   # ? is one character


def test_the_unsure_style_pattern_is_searched_on_the_printed_style():
    b = _brand(colour_codes_unsure=UNSURE)
    assert brandm.colour_code_of(b, "ZZ7FW9", "black") is None
    assert brandm.colour_code_of(b, "XZZ7FW9", "black") == "BK"
    assert brandm.colour_code_of(b, "ZZ7FW9", "white") is None   # not in colour_codes at all
    assert brandm.colour_code_of(b, "ZZ01", "BLACK") == "BK"
    assert brandm.colour_code_of(b, " zz7fw9 ", "black") is None   # the style as the store keys it, never raw text


@pytest.mark.parametrize("bad", [["ZZ01"], {"ZZ01": "BW"}, {"ZZ01": {}}, {"ZZ01": {"BLACK": ""}}, {"": {"BLACK": "BW"}},
                                 {"ZZ01": {"BLACK": True}}])
def test_colour_codes_by_style_is_a_map_of_style_to_colour_lines(bad):
    with pytest.raises(brandm.BrandError, match="colour_codes_by_style"):
        _brand(colour_codes_by_style=bad)


@pytest.mark.parametrize("bad", [[], {"style": "x", "colours": ["B"]}, [{"style": "(", "colours": ["B"]}],
                                 [{"style": "^ZZ\\dFW", "colours": ["B"]}],
                                 [{"style": "(a+)+$", "colours": ["B"]}], [{"style": "ZZ[0-9]FW*", "colours": ["B"]}],
                                 [{"style": "x"}], [{"style": "x", "colours": []}], [{"style": "x", "colours": "B"}],
                                 [{"style": "x", "colours": ["B"], "why": 1}], [{"style": "x" * 201, "colours": ["B"]}]])
def test_colour_codes_unsure_is_a_list_of_style_patterns_and_colours(bad):
    with pytest.raises(brandm.BrandError, match="colour_codes_unsure"):
        _brand(colour_codes_unsure=bad)


def test_the_two_keys_need_a_join_key_with_a_colour_code():
    with pytest.raises(brandm.BrandError, match="neither join_key nor join_key_alt"):
        tf._brand(join_key="{style} {colour}", colour_codes_by_style={"ZZ01": {"BLACK": "BW"}})
    with pytest.raises(brandm.BrandError, match="neither join_key nor join_key_alt"):
        tf._brand(join_key="{style} {colour}", colour_codes_unsure=UNSURE)
    assert tf._brand(join_key="{style} {colour}", join_key_alt="{style} {colour_code}",
                     colour_codes_by_style={"ZZ01": {"BLACK": "BW"}})["colour_codes_by_style"] == {"ZZ01": {"BLACK": "BW"}}


@pytest.mark.parametrize("text", ["vendor: A\nvendor: B\n",
                                  "colour_codes_by_style:\n  ZZ01: {BLACK: BK}\n  ZZ01: {WHITE: WH}\n",
                                  "colour_codes: {BLACK: BK, BLACK: BW}\n"])
def test_a_key_given_twice_in_one_mapping_is_refused_never_silently_dropped(text, tmp_path):
    with pytest.raises(brandm.BrandError, match="given twice"):
        brandm.from_text(text, "test config")
    p = tmp_path / "zz.local.yaml"
    p.write_text(text)
    with pytest.raises(brandm.BrandError, match="given twice"):
        brandm.load(str(p))


def test_the_one_key_loader_still_reads_anchors_merges_and_plain_yaml():
    data = brandm._parse("a: &x {k: 1}\nb:\n  <<: *x\n  j: 2\nc: [1, 2]\n", "t")
    assert data == {"a": {"k": 1}, "b": {"k": 1, "j": 2}, "c": [1, 2]}
