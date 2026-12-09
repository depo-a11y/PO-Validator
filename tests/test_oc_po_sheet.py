"""finalize reads the PO from its Sheet1 tab by name: a tab dragged in front of it is never read as the PO, and a
workbook with no Sheet1 is one FAIL that names its tabs, with nothing written."""
import os

import openpyxl
import pytest

import test_oc_cartorder as co
import test_oc_tool as base
from oc import cartorder, catalog as catm, finalize, poxlsx
from test_oc_tool import catalog_path  # noqa: F401  (fixture)


def _tab_in_front(po, title="Review", header=("Line", "Note")):
    wb = openpyxl.load_workbook(po)
    ws = wb.create_sheet(title, 0)
    ws.append(list(header))
    ws.append(["1", "a reviewer's note"])
    wb.save(po)
    return po


def _outputs(prefix):
    return {n: open(prefix + n, "rb").read() for n in finalize.OUTPUTS if os.path.exists(prefix + n)}


def _data(prefix):
    out = {}
    for n in finalize.OUTPUTS:
        if os.path.exists(prefix + n):
            wb = openpyxl.load_workbook(prefix + n)
            out[n] = {ws.title: [[c for c in r] for r in ws.iter_rows(min_row=2, values_only=True)]
                      for ws in wb.worksheets}
    return out


def test_the_po_tab_is_named_sheet1():
    assert poxlsx.PO_SHEET == "Sheet1"


def test_a_tab_dragged_in_front_of_sheet1_changes_nothing_finalize_writes(catalog_path, tmp_path):
    cat = catm.load(catalog_path)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    plain = base._finalize_po(tmp_path / "a")
    moved = _tab_in_front(base._finalize_po(tmp_path / "b"))
    assert openpyxl.load_workbook(moved).sheetnames == ["Review", poxlsx.PO_SHEET]
    a = finalize.run(plain, base.BRAND, cat, str(tmp_path / "a-"))
    b = finalize.run(moved, base.BRAND, cat, str(tmp_path / "b-"))
    assert not [c for c in b if c["Result"] == "FAIL"], b
    assert [c["Check"] for c in a] == [c["Check"] for c in b]
    da, db = _data(str(tmp_path / "a-")), _data(str(tmp_path / "b-"))
    assert da and set(da) == set(db)
    for name in da:   # data rows (row 2 on) of every sheet; the run id differs by prefix only
        assert da[name].keys() == db[name].keys()
        for sheet in da[name]:
            assert da[name][sheet] == db[name][sheet], (name, sheet)


def test_a_workbook_with_no_sheet1_is_one_fail_naming_its_tabs_and_nothing_is_written(catalog_path, tmp_path):
    po = base._finalize_po(tmp_path)
    wb = openpyxl.load_workbook(po)
    wb[poxlsx.PO_SHEET].title = "PO"
    wb.save(po)
    _tab_in_front(po)
    prefix = str(tmp_path / "x-")
    for name in finalize.OUTPUTS:   # a stale run's files at this prefix go too
        open(prefix + name, "w").close()
    checks = finalize.run(po, base.BRAND, catm.load(catalog_path), prefix)
    fails = [c for c in checks if c["Result"] == "FAIL"]
    assert fails[0]["Check"] == poxlsx.SHEET_CHECK, checks
    assert "no 'Sheet1' tab" in fails[0]["Detail"] and "Review, PO" in fails[0]["Detail"]
    assert fails[-1]["Check"].startswith("All or nothing")
    assert len(fails) == 2
    assert not _outputs(prefix)
    assert os.path.exists(prefix + "finalize-checks.xlsx")


def test_read_po_by_name_refuses_a_missing_tab_and_reads_the_named_one(tmp_path):
    po = _tab_in_front(base._finalize_po(tmp_path))
    header, rows = poxlsx.read_po(po, sheet=poxlsx.PO_SHEET)
    assert header[: len(poxlsx.PO_HEADER)] == poxlsx.PO_HEADER and len(rows) == 2
    with pytest.raises(poxlsx.SheetError, match="no 'Nope' tab"):
        poxlsx.read_po(po, sheet="Nope")
    first, _ = poxlsx.read_po(po)   # no name: the first tab, as reconcile and the cart's prior PO read
    assert first == ["Line", "Note"]


def test_the_run_name_reads_the_season_from_sheet1_too(tmp_path):
    po = _tab_in_front(base._finalize_po(tmp_path), header=(poxlsx.SEASON, "Command"))
    wb = openpyxl.load_workbook(po)
    wb["Review"]["A2"], wb["Review"]["B2"] = "F/W 99", "NEW"
    wb.save(po)
    assert finalize.po_season(po) == "S/S 27"


def test_a_cart_header_on_sheet1_is_found_with_a_tab_in_front(tmp_path):
    po, _, _ = co._po(tmp_path)
    co._drop(po, "Checks", "Review")
    assert [w for w, _ in cartorder.cart_signals(po)] == ["header"]
    _tab_in_front(po, title="Notes")
    assert [w for w, _ in cartorder.cart_signals(po)] == ["header"]
