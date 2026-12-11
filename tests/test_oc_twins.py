"""Unisex twins (Colwyn, 2026-11-13, "yes build it that way"): a style live as both a MEN and a WOMEN product on one
manufacture_code keeps both codes, and all of a line's units go to the listing of the order's gender (the line's, then
the document's, then the brand's default_gender), the row shaded amber naming the other listing. Never split. Any
other pair of live products on one code still stops the draft. Proved through service.draft, with the Checks."""
import csv

import pytest

from oc import catalog as catm
from oc import complete, finalize, poxlsx, reconcile, service
from oc.draft import TWIN_CHECK, TWIN_SRC
from oc.poxlsx import CODE
from test_oc_tool import BRAND, CAT_COLS, _hist, _tags, _variant

CODE_T = "ZZ0100 A1"
MEN_T, WOMEN_T = "MEN CLOTHING T-SHIRTS SHORT SLEEVE", "WOMEN CLOTHING T-SHIRTS SHORT SLEEVE"


def _catalog(tmp_path, pairs):
    """pairs: (pid, type, created) per live product on CODE_T."""
    rows = []
    for pid, ptype, created in pairs:
        for i, size in enumerate(["S", "M"]):
            r = _variant(pid, f"Twin Tee {pid} in Black", ptype, "Active", CODE_T, "BLACK", size, f"ZXFW26{pid}{i}",
                         "300.00", "300.00", "87.37", i == 0)
            if i == 0:
                r["Created At"] = created
            rows.append(r)
    p = tmp_path / "catalog.csv"
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CAT_COLS)
        w.writeheader()
        w.writerows(rows)
    return str(p)


SAME_DAY = (("1", MEN_T, "2025-01-01 10:00:00 +1100"), ("2", WOMEN_T, "2025-01-01 16:30:00 +1100"))


def _docs(line_gender=None, doc_gender=None, qty=3):
    return [dict(doc="D1", collection="TEST", gender=doc_gender, total_qty=qty, net=10.0 * qty, currency="EUR",
                 label=None, lines=[dict(line_no=1, style="ZZ0100", fabric=None, colour="A1", product_class="T-SHIRT",
                                         gender=line_gender, sizes={"S": qty - 1, "M": 1}, qty=qty, price=10.0,
                                         line_value=10.0 * qty)])]


def _draft(tmp_path, monkeypatch, docs, pairs=SAME_DAY, brand=BRAND):
    cat = _catalog(tmp_path, pairs)
    monkeypatch.setattr(service, "read_oc", lambda *a, **k: (docs, [], None))
    po, review, checks = service.draft(str(tmp_path / "oc.pdf"), cat, brand)
    return po, review.to_dict("records"), checks, cat


def _rows(tmp_path, po):
    out = tmp_path / "po.xlsx"
    out.write_bytes(po)
    return str(out), poxlsx.read_po(str(out))[1]


def _by(checks):
    return {c["Check"]: c for c in checks}


@pytest.mark.parametrize("line, doc, default, want, said", [
    ("WOMEN", "MEN", "MEN", "2", "printed on D1 line 1"),
    (None, "WOMEN", "MEN", "2", "printed on the document D1"),
    (None, None, "WOMEN", "2", "the brand config's default_gender"),
    (None, None, "MEN", "1", "the brand config's default_gender"),
    ("MEN", "WOMEN", "WOMEN", "1", "printed on D1 line 1"),
], ids=["line beats document", "document beats default", "default WOMEN", "default MEN", "line MEN"])
def test_every_unit_goes_to_the_listing_of_the_orders_gender(tmp_path, monkeypatch, line, doc, default, want, said):
    po, review, checks, _ = _draft(tmp_path, monkeypatch, _docs(line, doc), brand=dict(BRAND, default_gender=default))
    assert po is not None and service.blocking(checks) == []
    _, rows = _rows(tmp_path, po)
    assert {str(r["ID"]) for r in rows} == {want}
    assert {(r["Command"], r["Option2 Value"], r["Order Qty"]) for r in rows} == {("MERGE", "S", 2), ("MERGE", "M", 1)}
    c = _by(checks)
    assert c["Qty per code+size equals the OC"]["Result"] == "PASS"
    assert "Join key resolves to one live product" not in c
    other = "1" if want == "2" else "2"
    assert c[TWIN_CHECK]["Result"] == "WARN"
    assert f"3 units on {want} " in c[TWIN_CHECK]["Detail"] and f"also live as {other} " in c[TWIN_CHECK]["Detail"]
    assert said in c[TWIN_CHECK]["Detail"]
    ids = [x for x in review if x["Column"] == "ID"]
    assert ids and all(x["Source"] == TWIN_SRC and x["Colour"] == "amber" for x in ids)
    assert all(f"also live as {other} " in x["Why"] and said in x["Why"] for x in ids)


def test_the_whole_row_is_amber_where_it_would_be_green(tmp_path, monkeypatch):
    po, review, _, _ = _draft(tmp_path, monkeypatch, _docs("WOMEN"))
    mine = [x for x in review if x["Code"] == CODE_T and x["Column"] in ("Command", "Title", "Variant SKU", "Order Qty")]
    assert len(mine) == 8 and {x["Colour"] for x in mine} == {"amber"}


def test_a_twin_completes_finalizes_and_reconciles(tmp_path, monkeypatch):
    docs = _docs("WOMEN")
    po, _, checks, cat_path = _draft(tmp_path, monkeypatch, docs)
    path, rows = _rows(tmp_path, po)
    cat = catm.load(cat_path)
    done = _by(complete.run(path, docs, BRAND, cat, _hist(), _tags(), str(tmp_path / "done.xlsx")))
    for name in ("Qty per code+size equals the OC", "MERGE SKUs are the live SKU for that code+size"):
        assert done[name]["Result"] == "PASS", done[name]
    res = reconcile.compare(rows, rows, docs, brand=BRAND)
    assert res["hand_qty_mismatch"] == [] and res["draft_qty_mismatch"] == []
    fin = finalize.run(path, BRAND, cat, str(tmp_path / "run-"))
    assert not service.fails(fin), service.fails(fin)
    assert not [c for c in fin if "AMBIGUOUS" in str(c.get("Detail"))]


def test_two_genders_ordered_on_one_code_go_one_to_each_listing(tmp_path, monkeypatch):
    docs = _docs("WOMEN")
    docs[0]["lines"].append(dict(docs[0]["lines"][0], line_no=2, gender="MEN", sizes={"M": 2}, qty=2, line_value=20.0))
    docs[0].update(total_qty=5, net=50.0)
    po, _, checks, _ = _draft(tmp_path, monkeypatch, docs)
    assert po is not None and service.blocking(checks) == []
    _, rows = _rows(tmp_path, po)
    got = {(str(r["ID"]), r["Option2 Value"], r["Order Qty"]) for r in rows}
    assert got == {("2", "S", 2), ("2", "M", 1), ("1", "S", 0), ("1", "M", 2)}
    assert _by(checks)["Qty per code+size equals the OC"]["Result"] == "PASS"


@pytest.mark.parametrize("pairs, why", [
    ((("1", MEN_T, "2025-01-01 10:00:00 +1100"), ("2", WOMEN_T, "2025-03-01 10:00:00 +1100")), "created apart"),
    ((("1", WOMEN_T, "2025-01-01 10:00:00 +1100"), ("2", WOMEN_T, "2025-01-01 10:00:00 +1100")), "one gender"),
    (SAME_DAY + (("3", WOMEN_T, "2025-01-01 10:00:00 +1100"),), "three listings"),
    ((("1", MEN_T, "2025-01-03 10:00:00 +1100"), ("2", WOMEN_T, "2025-01-20 10:00:00 +1100")), "same month"),
    ((("1", MEN_T, ""), ("2", WOMEN_T, "")), "no Created At"),
], ids=["created on two days", "both WOMEN", "three listings", "two days of one month", "no Created At"])
def test_any_other_pair_is_a_flag_row_for_a_person(tmp_path, monkeypatch, pairs, why):
    po, _, checks, _ = _draft(tmp_path, monkeypatch, _docs("WOMEN"), pairs=pairs)
    warn = [c for c in checks if c["Check"] == "Join key resolves to one live product"]
    assert po is not None and warn and warn[0]["Result"] == "WARN" and "AMBIGUOUS" in warn[0]["Detail"]
    assert {r["Command"] for r in _rows(tmp_path, po)[1]} == {"FLAG"}
    assert TWIN_CHECK not in _by(checks)


def test_an_order_gender_neither_twin_has_is_flagged_and_says_so(tmp_path, monkeypatch):
    po, _, checks, _ = _draft(tmp_path, monkeypatch, _docs("UNISEX"))
    warn = [c for c in checks if c["Check"] == "Join key resolves to one live product"]
    assert po is not None and "a gender twin, and the order's gender UNISEX is neither" in warn[0]["Detail"]
    assert all("UNISEX is neither" in str(r["Flag"]) for r in _rows(tmp_path, po)[1])


def test_a_po_row_picks_its_twin_by_id_and_a_stranger_id_picks_neither(tmp_path):
    cat = catm.load(_catalog(tmp_path, SAME_DAY))
    assert cat.match(CODE_T, pid="2")[0]["id"] == "2" and cat.match(CODE_T, pid="1")[0]["id"] == "1"
    assert cat.match(CODE_T, pid=catm.row_id(2.0))[0]["id"] == "2"
    assert cat.match(CODE_T, pid="9")[0] is None and cat.match(CODE_T)[0] is None
    assert catm.row_id(None) == "" and catm.row_id("8123.0") == "8123" and catm.row_id(" 8123 ") == "8123"


@pytest.mark.parametrize("on_line, said", [(True, "printed on D1 line 1 (collection)"),
                                           (False, "printed on the document D1 (ship-to/bill-to account)")],
                         ids=["line's collection", "document's account"])
def test_the_twin_note_keeps_where_the_reader_found_the_gender(tmp_path, monkeypatch, on_line, said):
    docs = _docs("WOMEN" if on_line else None, None if on_line else "WOMEN")
    if on_line:
        docs[0]["lines"][0]["gender_from"] = "collection"
    else:
        docs[0]["gender_from"] = "ship-to/bill-to account"
    _, review, checks, _ = _draft(tmp_path, monkeypatch, docs)
    assert said in _by(checks)[TWIN_CHECK]["Detail"]
    assert all(said in x["Why"] for x in review if x["Column"] == "ID")
