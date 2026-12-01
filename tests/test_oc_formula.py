"""A hand PO that carries formulas: one FAIL naming each column's rows, never a traceback and never a guessed value."""
import os

import openpyxl
import pytest

import test_oc_tool as base
import test_oc_service as svc
from oc import catalog as catm, finalize, poxlsx, service
from test_oc_tool import catalog_path  # noqa: F401  (fixture)


def _with_formulas(po, cells):
    """Overwrite {(row, header or column letter): formula} in a synthetic PO."""
    wb = openpyxl.load_workbook(po)
    ws = wb.active
    for (row, col), f in cells.items():
        letter = poxlsx.col_letter(poxlsx.PO_HEADER, col) if col in poxlsx.PO_HEADER else col
        ws[f"{letter}{row}"] = f
    wb.save(po)
    return po


def _wholesale(row):
    return f"{poxlsx.col_letter(poxlsx.PO_HEADER, 'Wholesale Price')}{row}"


def _cost_formulas():
    return {(r, "Variant Cost"): f"={_wholesale(r)}/0.5" for r in (2, 3)}


def test_finalize_fails_a_po_with_formulas_naming_each_column_once_and_says_paste_values(base_catalog, tmp_path):
    po = _with_formulas(base._finalize_po(tmp_path), _cost_formulas())
    prefix = str(tmp_path / "x-")
    for name in finalize.OUTPUTS:   # a stale run's files at this prefix go too
        open(prefix + name, "w").close()
    checks = finalize.run(po, base.BRAND, base_catalog, prefix)
    fails = [c for c in checks if c["Result"] == "FAIL"]
    assert fails[0]["Check"] == poxlsx.FORMULA_CHECK, checks
    detail = fails[0]["Detail"]
    cost = poxlsx.col_letter(poxlsx.PO_HEADER, "Variant Cost")
    assert f"sheet Sheet, column {cost} (Variant Cost): rows 2-3" in detail   # openpyxl's default sheet name
    assert detail.count("Variant Cost") == 1
    assert "Paste Special" in detail and "Values" in detail
    assert fails[-1]["Check"].startswith("All or nothing")
    assert not any(os.path.exists(prefix + n) for n in finalize.OUTPUTS)
    assert os.path.exists(prefix + "finalize-checks.xlsx")


def test_every_formula_column_is_named_unheaded_ones_too(tmp_path):
    unheaded = poxlsx.col_letter(poxlsx.PO_HEADER, None)
    cells = {**_cost_formulas(), (2, unheaded): "=P2/S2", (3, unheaded): "=P3/S3"}
    po = _with_formulas(base._finalize_po(tmp_path), cells)
    with pytest.raises(poxlsx.FormulaError) as e:
        poxlsx.read_po(po)
    assert isinstance(e.value, ValueError)   # callers that refuse an unreadable PO still catch it
    assert f"column {unheaded} (no header): rows 2-3" in str(e.value)
    assert "(Variant Cost): rows 2-3" in str(e.value)


@pytest.mark.parametrize("formula", [
    "=S2",          # a reference to a formula: its text would be read as the value
    "=AZ2",         # beyond the sheet's columns
    "=P1",          # the header row
    "=SUM(P2:P3)",
])
def test_a_reference_the_tool_cannot_resolve_is_refused_not_guessed(tmp_path, formula):
    cells = {**_cost_formulas(), (2, "Variant Compare At Price"): formula}
    po = _with_formulas(base._finalize_po(tmp_path), cells)
    with pytest.raises(poxlsx.FormulaError) as e:
        poxlsx.read_po(po)
    assert "(Variant Compare At Price): rows 2" in str(e.value)


def test_a_plain_reference_still_resolves(tmp_path):
    po = _with_formulas(base._finalize_po(tmp_path), {(2, "Variant Compare At Price"): "=P2"})
    _, rows = poxlsx.read_po(po)
    assert rows[0]["Variant Compare At Price"] == rows[0]["Variant Price"] == 800.0


def test_rows_are_given_as_ranges():
    assert poxlsx.row_ranges([2, 3, 4, 6, 9, 10]) == "2-4, 6, 9-10"


def test_the_page_shows_the_formula_check_not_a_read_error(tmp_path):
    po = _with_formulas(base._finalize_po(tmp_path), _cost_formulas())
    z, checks, _ = service.finalize(po, svc._catalog(tmp_path), svc._cfg(), when=svc.WHEN)
    assert z is None
    assert service.fails(checks)[0]["Check"] == poxlsx.FORMULA_CHECK


@pytest.fixture
def base_catalog(catalog_path):
    return catm.load(catalog_path)
