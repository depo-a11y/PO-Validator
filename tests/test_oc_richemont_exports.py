"""The Richemont reader (oc/adapters/richemont.py) with the brand's MAIN/PRE order exports (oc/orderexport.py), and an
OC that misprints a style the store and the exports hold: export_styles gives the line its store style as join_key_alt's
{style_alt}, so the line merges into the live product. Through service.draft, complete and reconcile.

Synthetic PDFs (tests/oc_synth_richemont.py) and synthetic exports only: every code, name, price and EAN is invented,
the years 2099, seasons 98 and 99."""
import io

import pytest

import test_oc_tool as base
from oc import brand as brandm, cartorder, catalog as catm, complete, orderexport as oe, poxlsx, reconcile, service
from oc.adapters import richemont
from oc.draft import oc_lines
from oc.poxlsx import CODE
from oc.resolve import EXPORT
from oc_synth_richemont import ARTICLES, CUSTOMER, LABEL, richemont_pdf
from test_oc_orderexport import ex_row, write_export

PRINTED, STORE = "ZZ9P0001Z001Z", "ZZ9P00001Z001Z"   # the OC drops a 0 the store and the exports print
PANTS, PANTS_LIVE = f"{PRINTED} Z01", f"{STORE} Z01"
BAG, BIKER = "ZZ1S0003ZZ003 Z03", "ZZ9V0005W005Z Z05"
LIVE_ONLY = [ARTICLES[i] for i in (0, 1, 6)]   # the pants (36, 38) and the biker (40): both live
WITH_BAG = [ARTICLES[i] for i in (0, 1, 3, 6)]   # and the goatskin bag (TU): not live
SEASON = "S/S 99"


def raw(**kw):
    data = {**base.BRAND, "adapter": "richemont", "vendor": "TEST MAISON", "oc_supplier": ["maison.test"],
            "oc_label": [LABEL], "oc_customer": [CUSTOMER], "join_key": "{style} {colour}",
            "join_key_alt": "{style_alt} {colour}", "export_styles": {PRINTED: STORE},
            "subcategory_types": {"SHOULDER BAG": "BAGS SHOULDER BAGS"},
            "colour_families": {"BLACK": ["black", "noir"], "BEIGE": ["beige"]}, **kw}
    return {k: v for k, v in data.items() if v is not None}


def cfg(**kw):
    return brandm.with_season(brandm.from_mapping(raw(**kw), "t"), SEASON)


def catalog(tmp_path, pants=PANTS_LIVE):
    rows = []
    for pid, title, ptype, code, colour, sizes in (
            ("71", "Test Pants in Black", "WOMEN CLOTHING PANTS TROUSERS", pants, "BLACK", ["36", "38", "40"]),
            ("72", "Test Biker Jacket in Black", "WOMEN CLOTHING JACKETS LEATHER", BIKER, "BLACK", ["38", "40"])):
        for i, s in enumerate(sizes):
            r = base._variant(pid, title, ptype, "Active", code, colour, s, f"ZXFW98{pid}{i}", "2990.00", "2990.00",
                              "700.00", i == 0)
            if i == 0:
                r.update({"Vendor": "TEST MAISON", catm.SEASON: "F/W 98", "Tags": "WOMEN, F/W 98"})
            rows.append(r)
    return base._write_catalog(tmp_path / "catalog.csv", rows)


def pdf(tmp_path, articles=LIVE_ONLY):
    return richemont_pdf(str(tmp_path / "rich.pdf"), articles=articles)


def by_check(checks):
    return {c["Check"]: c for c in checks}


def po_rows(po):
    return poxlsx.read_po(io.BytesIO(po))[1]


# ---- the store match: export_styles feeds join_key_alt ----------------------------------------------------------
def test_a_misprinted_style_merges_into_the_live_product_under_the_stores_code_and_every_check_passes(tmp_path):
    po, review, checks = service.draft(pdf(tmp_path), catalog(tmp_path), cfg())
    assert po is not None and [c for c in checks if c["Result"] == "FAIL"] == []
    by = by_check(checks)
    assert by["Qty per code+size equals the OC"]["Result"] == "PASS"
    assert by["PO Order Qty and Total Order equal the OC"]["Result"] == "PASS"
    assert by["Joined by join_key_alt (join_key finds no live product)"]["Detail"] == f"{PANTS} -> {PANTS_LIVE}"
    rows = [r for r in po_rows(po) if r[CODE] == PANTS_LIVE]
    assert {(r["Command"], str(r["ID"])) for r in rows} == {("MERGE", "71")}
    assert {r["Option2 Value"]: r["Order Qty"] for r in rows} == {"36": 1, "38": 2, "40": 0}
    assert not [r for r in po_rows(po) if r[CODE] == PANTS]


IGNORE = pytest.mark.parametrize("ignore,live", [(None, PANTS_LIVE), (" ", PANTS_LIVE.replace(" ", ""))],
                                 ids=["the store's code as join_key_alt makes it", "the store's code without its space"])


@IGNORE
def test_complete_and_reconcile_key_the_misprinted_line_by_the_stores_code(tmp_path, ignore, live):
    config, cat = cfg(match_ignore=ignore), catalog(tmp_path, live)
    po, _, _ = service.draft(pdf(tmp_path), cat, config)
    out = tmp_path / "po.xlsx"
    out.write_bytes(po)
    docs = richemont.parse_checked(pdf(tmp_path))
    done = by_check(complete.run(str(out), docs, config, catm.load(cat), base._hist(), base._tags(),
                                 str(tmp_path / "done.xlsx")))
    assert done["Qty per code+size equals the OC"]["Result"] == "PASS"
    assert done["Wholesale equals the OC on every row"]["Result"] == "PASS"
    _, rows = poxlsx.read_po(str(out))
    assert {r[CODE] for r in rows} == {live, BIKER}
    res = reconcile.compare(rows, rows, docs, brand=config)
    assert (res["draft_qty_mismatch"], res["hand_qty_mismatch"], res["draft_price_diff"]) == ([], [], [])


@IGNORE
def test_the_merge_rows_code_names_the_code_the_oc_prints(tmp_path, ignore, live):
    _, review, _ = service.draft(pdf(tmp_path), catalog(tmp_path, live), cfg(match_ignore=ignore))
    x = review[(review["Code"] == live) & (review["Column"] == CODE)]
    why = (f"990000001 line 1; the OC prints {PANTS}, the brand's join_key_alt '{{style_alt}} {{colour}}' gives "
           f"{PANTS_LIVE}" + ("" if ignore is None else ", this live code once ' ' is left out"))
    assert set(x["Why"]) == {why} and set(x["Value"]) == {live}


@pytest.mark.parametrize("drop", ["join_key_alt", "export_styles"])
def test_without_both_keys_the_misprinted_line_drafts_new_under_the_printed_code(tmp_path, drop):
    _, review, checks = service.draft(pdf(tmp_path), catalog(tmp_path), cfg(**{drop: None}))
    cmd = review[(review["Column"] == "Command")]
    assert set(cmd[cmd["Code"] == PANTS]["Value"]) == {"NEW"}
    assert "Joined by join_key_alt (join_key finds no live product)" not in by_check(checks)


def test_a_style_the_line_prints_as_its_own_style_alt_comes_before_export_styles():
    docs = [dict(doc="D1", collection=None, lines=[dict(line_no=1, style=PRINTED, fabric=None, colour="Z01",
                                                         sizes={"36": 1}, style_alt="ZZ9P1Z001Z")])]
    assert oc_lines(docs, cfg())[0]["code_alt"] == "ZZ9P1Z001Z Z01"
    docs[0]["lines"][0]["style_alt"] = None
    assert oc_lines(docs, cfg())[0]["code_alt"] == PANTS_LIVE


def test_export_styles_is_looked_up_by_the_style_as_the_config_reads_it():
    docs = [dict(doc="D1", collection=None, lines=[dict(line_no=1, style=PRINTED.lower(), fabric=None, colour="Z01",
                                                         sizes={"36": 1})])]
    assert oc_lines(docs, cfg())[0]["code_alt"] == PANTS_LIVE


# ---- seams: the store match and the order exports ---------------------------------------------------------------
def exports(tmp_path, pants_qty=(("36", 1), ("38", 2), ("40", ""))):
    d = tmp_path / "exports"
    d.mkdir(exist_ok=True)
    return [write_export(d / "MAIN-RTW.xlsx", [
                ex_row("99S", f"{STORE} Z01", "NOIR TEST", "Test Pants", 456.78, 1234, "PRET A PORTER", "DENIM",
                       "PANTALON / TROUSER", list(pants_qty)),
                ex_row("99S", BIKER, "NOIR", "Test Biker", 984.33, 2687, "PRET A PORTER", "LEATHER", "JACKET",
                       [("38", ""), ("40", 1)])]),
            write_export(d / "MAIN-BAGS.xlsx", [
                ex_row("99S", BAG, "BEIGE TEST 2", "Test Goatskin Bag", 417.9, 1573, "LEATHER GOODS WOMAN",
                       "LARGE LEATHER GOOD", "SHOULDER BAG", [("TU", 1)])])]


def test_a_line_joined_by_join_key_alt_still_joins_its_order_export(tmp_path):
    po, _, checks = service.draft(pdf(tmp_path), catalog(tmp_path), cfg(), order_exports=exports(tmp_path))
    by = by_check(checks)
    assert po is not None and [c for c in checks if c["Result"] == "FAIL"] == []
    assert by[oe.MATCH_CHECK]["Detail"].startswith("2 of 2 OC codes are in the order exports")
    assert by[oe.OC_ONLY_CHECK]["Detail"] == "0 code(s), drafted without order export data"
    assert by[oe.EXPORT_ONLY_CHECK]["Detail"].startswith("1 line(s), never drafted: " + BAG)
    assert oe.NEAR_CHECK not in by and oe.DISAGREE_CHECK not in by
    assert by[oe.TRANSLATED_CHECK]["Detail"] == f"{PANTS}: MAIN-RTW.xlsx row 2 (99S) prints style {STORE}"
    assert by["Joined by join_key_alt (join_key finds no live product)"]["Detail"] == f"{PANTS} -> {PANTS_LIVE}"


def test_an_export_that_disagrees_with_a_line_joined_by_join_key_alt_is_named_by_the_ocs_code(tmp_path):
    _, _, checks = service.draft(pdf(tmp_path), catalog(tmp_path), cfg(),
                                 order_exports=exports(tmp_path, (("36", 2), ("38", 2))))
    assert by_check(checks)[oe.DISAGREE_CHECK]["Detail"] == \
        f"{PANTS} quantity: size 36 MAIN-RTW.xlsx row 2 (99S) 2, OC 1"


def test_a_tu_line_of_the_reader_takes_its_export_facts_and_keeps_its_ean_on_the_stores_size(tmp_path):
    po, review, checks = service.draft(pdf(tmp_path, WITH_BAG), catalog(tmp_path), cfg(), order_exports=exports(tmp_path))
    by = by_check(checks)
    assert by["Qty per code+size equals the OC"]["Result"] == "PASS" and oe.DISAGREE_CHECK not in by
    assert [c["Check"] for c in checks if c["Result"] == "FAIL"] == ["Every NEW row has a retail price"]   # EUR RSP*
    bag = review[review["Code"] == BAG]

    def one(column):
        (v,) = bag[bag["Column"] == column].itertuples()
        return v
    assert (one("Type").Value, one("Type").Source) == ("WOMEN BAGS SHOULDER BAGS", EXPORT)
    assert (one("Option1 Value").Value, one("Option1 Value").Source) == ("BEIGE", EXPORT)
    assert one("Option2 Value").Value == "OS"
    ean = one("Variant Metafield: Variant.gtin [single_line_text_field]")
    assert (ean.Value, ean.Source) == ("2000000000039", "OC")


# ---- seams: the store match and a PO drafted before the OC (--prior) -------------------------------------------
@IGNORE
def test_a_prior_po_that_holds_the_stores_code_shows_no_change_from_the_misprinting_oc(tmp_path, ignore, live):
    config, cat = cfg(match_ignore=ignore), catalog(tmp_path, live)
    po, _, _ = service.draft(pdf(tmp_path), cat, config)
    prior = tmp_path / "prior.xlsx"
    prior.write_bytes(po)
    again, _, checks = service.draft(pdf(tmp_path), cat, config, prior_path=str(prior))
    assert again is not None
    assert by_check(checks)[cartorder.CHANGES_CHECK]["Result"] == "INFO"
    assert "no quantity, price or code changed" in by_check(checks)[cartorder.CHANGES_CHECK]["Detail"]


def test_the_cli_keys_a_prior_po_the_same_way(tmp_path):
    import openpyxl
    import yaml
    from oc import cli
    conf = tmp_path / "rich.local.yaml"
    conf.write_text(yaml.safe_dump({k: v for k, v in raw().items() if k != "season"}, allow_unicode=True))
    cat = catalog(tmp_path)
    po, _, _ = service.draft(pdf(tmp_path), cat, cfg())
    prior, out = tmp_path / "prior.xlsx", tmp_path / "po.xlsx"
    prior.write_bytes(po)
    cli.main(["draft", "--season", SEASON, "--oc", pdf(tmp_path), "--catalog", cat, "--brand", "rich",
              "--brand-config", str(conf), "--prior", str(prior), "--out", str(out)])
    rows = list(openpyxl.load_workbook(out)["Checks"].iter_rows(values_only=True))
    got = {r[rows[0].index("Check")]: r[rows[0].index("Result")] for r in rows[1:]}
    assert got[cartorder.CHANGES_CHECK] == "INFO"
