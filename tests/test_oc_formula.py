"""A hand PO that carries formulas: one FAIL naming each column's rows, never a traceback and never a guessed value."""
import os

import openpyxl
import pandas as pd
import pytest
import yaml

import test_oc_tool as base
import test_oc_cartorder as co
import test_oc_service as svc
import validator_core as core
from oc import catalog as catm, cli, complete, finalize, history as histm, poxlsx, service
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


# ---- oc complete reads through the same scan: the formulas read_po refuses, complete refuses the same way ----

COMPLETE_CASES = {
    "a ref to a formula cell": {(2, "Variant Cost"): f"={_wholesale(2)}", (2, "Variant Compare At Price"): "=S2"},
    "a ref to the header row": {(2, "Variant Compare At Price"): "=P1"},
    "a ref beyond the sheet's columns": {(2, "Variant Compare At Price"): "=AZ2"},
    "a calculation": {(2, "Variant Compare At Price"): "=P2*1"},
}


def _read_po_refusal(po):
    with pytest.raises(poxlsx.FormulaError) as e:
        poxlsx.read_po(po)
    return str(e.value)


def _complete(po, catalog, out):
    return complete.run(po, base._docs(), base.BRAND, catalog, base._hist(), base._tags(), str(out))


@pytest.mark.parametrize("cells", COMPLETE_CASES.values(), ids=COMPLETE_CASES.keys())
def test_complete_refuses_what_read_po_refuses_as_the_same_one_fail_and_writes_nothing(base_catalog, tmp_path, cells):
    po = _with_formulas(base._finalize_po(tmp_path), cells)
    out = tmp_path / "done.xlsx"
    checks = _complete(po, base_catalog, out)
    assert checks == [dict(Check=poxlsx.FORMULA_CHECK, Result="FAIL", Detail=_read_po_refusal(po))]
    assert "(Variant Compare At Price): rows 2 " in checks[0]["Detail"] and "Paste Special" in checks[0]["Detail"]
    assert not out.exists()


def test_complete_still_reads_a_plain_reference_and_its_own_compare_at_formula(base_catalog, tmp_path):
    po = _with_formulas(base._finalize_po(tmp_path), {(2, "Variant Compare At Price"): "=P2"})
    out = tmp_path / "done.xlsx"
    checks = _complete(po, base_catalog, out)
    assert poxlsx.FORMULA_CHECK not in {c["Check"] for c in checks}
    _, rows = poxlsx.read_po(str(out))
    assert rows[0]["Variant Compare At Price"] == 800.0


def _set(path, name, row, value):
    wb = openpyxl.load_workbook(path)
    ws = wb.worksheets[0]
    ws.cell(row, [c.value for c in ws[1]].index(name) + 1).value = value
    wb.save(path)


@pytest.mark.parametrize("name,formula", [
    ("Variant Cost", "=SUM(1,2)"),   # refused where complete reads the cell
    ("Body HTML", "=A1"),            # read by complete as the header's text, then refused by the cart PO's read_po
])
def test_complete_on_a_cart_po_with_formulas_is_the_same_fail_not_a_traceback(tmp_path, name, formula):
    prior, _, _ = co._po(tmp_path)
    _set(prior, name, 2, formula)
    out = tmp_path / "done.xlsx"
    checks = complete.run(prior, co._oc(), co.BRAND, catm.load(co.catalog_csv(tmp_path)), histm.History([]),
                          core.load_tag_lookup(), str(out))
    assert checks == [dict(Check=poxlsx.FORMULA_CHECK, Result="FAIL", Detail=_read_po_refusal(prior))]
    assert not out.exists()


def test_the_cli_prints_complete_s_formula_fail_whole_and_says_nothing_was_written(catalog_path, tmp_path, capsys,
                                                                                   monkeypatch):
    cfg = tmp_path / "zz.local.yaml"
    cfg.write_text(yaml.safe_dump(base.BRAND))
    monkeypatch.setattr(service, "read_oc", lambda *a, **k: (base._docs(), [], None))
    po = _with_formulas(base._finalize_po(tmp_path), {**_cost_formulas(), **COMPLETE_CASES["a calculation"]})
    out = tmp_path / "done.xlsx"
    rc = cli.main(["complete", "--season", "S/S 27", "--po", po, "--oc", "oc.pdf", "--catalog", catalog_path,
                   "--brand", "zz", "--brand-config", str(cfg), "--out", str(out)])
    printed = capsys.readouterr().out
    assert rc == 1 and not out.exists()
    assert f"[FAIL] {poxlsx.FORMULA_CHECK}: {_read_po_refusal(po)}\n" in printed   # whole: the instruction comes last
    assert f"-> {out}" not in printed and "nothing written" in printed


def test_value_at_refuses_on_its_own_what_scan_refuses():
    sheet = ({2: [1, "=A2*2", "=B2", "=A1", "=A2"]}, {2: [False, True, True, True, True]})
    assert poxlsx.value_at(sheet, 2, 0) == 1 and poxlsx.value_at(sheet, 2, 4) == 1
    for j in (1, 2, 3):   # a calculation, a ref to a formula cell, a ref to the header row
        with pytest.raises(poxlsx.FormulaError):
            poxlsx.value_at(sheet, 2, j)
    assert poxlsx.value_at(({2: ["=A2"]}, {2: [False]}), 2, 0) == "=A2"   # text that starts with '=' stays text


def test_complete_reads_a_plain_ref_and_the_value_it_writes_over_one(base_catalog, tmp_path):
    wholesale = poxlsx.col_letter(poxlsx.PO_HEADER, "Wholesale Price")
    po = _with_formulas(base._finalize_po(tmp_path), {(2, "Wholesale Price"): f"={wholesale}3"})
    checks = _complete(po, base_catalog, tmp_path / "a.xlsx")
    assert {c["Check"]: c["Result"] for c in checks}["Wholesale equals the OC on every row"] == "PASS", checks
    checks = complete.run(po, base._docs(), base.BRAND, base_catalog, base._hist(), base._tags(),
                          str(tmp_path / "b.xlsx"), price_overrides={"S99WS0001P0001 900": 200.0})
    assert {c["Check"]: c["Result"] for c in checks}["Wholesale equals the OC on every row"] == "PASS", checks


def test_complete_never_writes_a_compare_at_formula_its_own_reader_or_finalize_refuses(base_catalog, tmp_path):
    """Review 2026-12-01-buyer-6 F1: a NEW row whose price is a plain copy of another row's (=P3) and whose compare-at
    is blank. A '=P2' compare-at would point at a formula cell, which value_at and finalize refuse; complete writes the
    price's value there instead, and finalize takes the workbook."""
    price = poxlsx.col_letter(poxlsx.PO_HEADER, "Variant Price")
    po = _with_formulas(base._finalize_po(tmp_path), {(2, "Variant Price"): f"={price}3"})
    _set(po, "Variant Compare At Price", 2, None)
    out = tmp_path / "done.xlsx"
    checks = _complete(po, base_catalog, out)
    assert poxlsx.FORMULA_CHECK not in {c["Check"] for c in checks}, checks
    ws = openpyxl.load_workbook(out).worksheets[0]
    cmp_ = ws[f"{poxlsx.col_letter(poxlsx.PO_HEADER, 'Variant Compare At Price')}2"]
    assert (cmp_.value, cmp_.data_type) == (800, "n")   # the price's value, not a formula
    _, rows = poxlsx.read_po(str(out))
    assert rows[0]["Variant Price"] == 800.0
    fin = finalize.run(str(out), base.BRAND, base_catalog, str(tmp_path / "x-"))
    assert not [c for c in fin if c["Result"] == "FAIL"], fin
    pu_new = pd.read_excel(tmp_path / "x-PU-new.xlsx", dtype=str)
    assert set(pu_new["Variant Compare At Price"]) == {"800"}


def test_complete_never_writes_a_compare_at_formula_another_formula_already_copies(base_catalog, tmp_path):
    """Review 2026-12-01-buyer-7: row 2's compare-at is blank and row 3's is a hand '=Q2' (scan accepts it: Q2 is a
    value). A '=P2' in Q2 would turn row 3's ref into a ref to a formula, which value_at and finalize refuse; complete
    writes row 2's price value instead, and finalize takes the workbook."""
    cmp_col = poxlsx.col_letter(poxlsx.PO_HEADER, "Variant Compare At Price")
    po = _with_formulas(base._finalize_po(tmp_path), {(3, "Variant Compare At Price"): f"={cmp_col}2"})
    _set(po, "Variant Compare At Price", 2, None)
    out = tmp_path / "done.xlsx"
    checks = _complete(po, base_catalog, out)
    assert poxlsx.FORMULA_CHECK not in {c["Check"] for c in checks}, checks
    ws = openpyxl.load_workbook(out).worksheets[0]
    assert (ws[f"{cmp_col}2"].value, ws[f"{cmp_col}2"].data_type) == (800, "n")
    assert ws[f"{cmp_col}3"].value == f"={cmp_col}2"   # the person's formula is kept
    review = pd.read_excel(out, sheet_name="Review")
    why = review[(review["Row"] == 2) & (review["Column"] == "Variant Compare At Price")]["Why"].tolist()
    assert len(why) == 1 and f"row 3's {cmp_col}3" in why[0], why
    _, rows = poxlsx.read_po(str(out))
    assert rows[1]["Variant Compare At Price"] == 800.0
    fin = finalize.run(str(out), base.BRAND, base_catalog, str(tmp_path / "x-"))
    assert not [c for c in fin if c["Result"] == "FAIL"], fin
    pu_new = pd.read_excel(tmp_path / "x-PU-new.xlsx", dtype=str)
    assert set(pu_new["Variant Compare At Price"]) == {"800"}


def test_any_formula_error_after_complete_s_own_writes_is_the_one_fail_and_nothing_is_written(base_catalog, tmp_path,
                                                                                              monkeypatch):
    """The catch is run()'s, not scan's: a FormulaError raised once complete has written cells (here from its checks)
    is the same single FAIL through the normal return, never a traceback, and the out file is never saved."""
    po = base._finalize_po(tmp_path)
    _set(po, "Variant Compare At Price", 2, None)   # so complete writes before the checks run

    def boom(*a, **k):
        raise poxlsx.FormulaError("row 9: refused")
    monkeypatch.setattr(complete, "_checks", boom)
    out = tmp_path / "done.xlsx"
    assert _complete(po, base_catalog, out) == [dict(Check=poxlsx.FORMULA_CHECK, Result="FAIL", Detail="row 9: refused")]
    assert not out.exists()


def test_a_formula_complete_broke_is_said_as_complete_s_fault_not_a_paste_values_instruction(base_catalog, tmp_path,
                                                                                            monkeypatch):
    """Without the inbound check (referrers stubbed out), complete's '=P2' makes row 3's hand '=Q2' a copy of a copy.
    The catch still returns one FAIL with nothing written, and its Detail says the tool did it."""
    cmp_col = poxlsx.col_letter(poxlsx.PO_HEADER, "Variant Compare At Price")
    po = _with_formulas(base._finalize_po(tmp_path), {(3, "Variant Compare At Price"): f"={cmp_col}2"})
    _set(po, "Variant Compare At Price", 2, None)
    monkeypatch.setattr(complete, "referrers", lambda *a: [])
    out = tmp_path / "done.xlsx"
    checks = _complete(po, base_catalog, out)
    assert [(c["Check"], c["Result"]) for c in checks] == [(poxlsx.FORMULA_CHECK, "FAIL")], checks
    detail = checks[0]["Detail"]
    assert f"row 3's formula ={cmp_col}2" in detail and "fault in complete, not in the PO" in detail
    assert "Paste Special" not in detail
    assert not out.exists()
