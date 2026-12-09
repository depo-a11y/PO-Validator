"""Inventory location columns in every OC output: the closed Marais Men - Chadstone is gone (main 2a92294), the rest
are unchanged."""
import io
import zipfile

import openpyxl

import test_oc_service as svc
import validator_core as core
from oc import service

CHADSTONE = "Inventory Available: Marais Men - Chadstone"
LOCATIONS = ["Inventory Available: Defective", "Inventory Available: Marais Men - QV",
             "Inventory Available: Marais Women - Bourke", "Inventory Available: Marais Women - QV",
             "Inventory Available: Photoshoot", "Inventory Available: Warehouse"]


def _outputs(tmp_path):
    z, checks, _ = service.finalize(svc._full_po(tmp_path), svc._catalog(tmp_path), svc._cfg(), when=svc.WHEN)
    assert z is not None, service.fails(checks)
    out = {}
    with zipfile.ZipFile(io.BytesIO(z)) as zf:
        for name in zf.namelist():
            if name.endswith(".xlsx"):
                wb = openpyxl.load_workbook(io.BytesIO(zf.read(name)), read_only=True)
                out[name] = {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
    return out


def test_the_gate_lists_every_open_location_and_not_chadstone():
    assert core.INVENTORY_COLS == LOCATIONS
    assert [c for c in core.COLUMNS_IN_ORDER if c.startswith("Inventory Available:")] == LOCATIONS
    assert [c for c in core.OPTIONAL_COLS if c.startswith("Inventory Available:")] == LOCATIONS
    i = core.COLUMNS_IN_ORDER.index("Variant Cost")
    assert core.COLUMNS_IN_ORDER[i + 1:i + 1 + len(LOCATIONS)] == LOCATIONS
    assert core.COLUMNS_IN_ORDER[i + 1 + len(LOCATIONS)] == "Variant Inventory Tracker"


def test_no_oc_output_carries_chadstone(tmp_path):
    out = _outputs(tmp_path)
    assert {n[len(svc.PREFIX):] for n in out} >= {"PU-new.xlsx", "PU-merge.xlsx", "PU-merge-new-sizes.xlsx",
                                                  "PU-merge-ROLLBACK.xlsx", "Delivery.xlsx"}
    hits = [(n, s) for n, sheets in out.items() for s, rows in sheets.items()
            if any(CHADSTONE in (str(v) for v in row) for row in rows)]
    assert hits == []


def test_pu_new_carries_the_other_locations_in_order_all_zero(tmp_path):
    (sheets,) = [s for n, s in _outputs(tmp_path).items() if n.endswith("-PU-new.xlsx")]
    (rows,) = sheets.values()
    header, body = rows[0], rows[1:]
    assert [h for h in header if str(h).startswith("Inventory Available:")] == LOCATIONS
    assert body and all(float(r[header.index(c)]) == 0 for r in body for c in LOCATIONS)


def test_the_new_stock_builder_lists_the_same_locations():
    """builders/new_stock_create_po.py runs on import, so its three lists are read from the source."""
    import re
    from pathlib import Path
    src = (Path(core.__file__).parent / "builders" / "new_stock_create_po.py").read_text()
    assert CHADSTONE not in src
    assert sorted(set(re.findall(r'"(Inventory Available: [^"]+)"', src))) == sorted(LOCATIONS)
