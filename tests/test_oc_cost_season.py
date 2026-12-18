"""cost_multiplier per season (Colwyn 2026-12-18: "One per season in file"): a map of the store's season spelling to
the multiplier, or to a map of selling session to multiplier (MM6 MAIN and AVP), picked by the run's season and the
order's file name. A season the map does not list holds. A plain number keeps working as it always has."""
import io

import openpyxl
import pytest

import test_oc_service as svc
from oc import brand as brandm, poxlsx, service
from test_oc_service import oc_stub  # noqa: F401  (the fixture)

MAP = {"S/S 27": 1.37, "F/W 26": 1.33}
SESSIONS = {"S/S 27": {"MAIN": 1.7, "AVP": 1.75}}


def _text(mult):
    return svc._yaml(dict(svc.REQ, cost_multiplier=mult))


def test_a_plain_multiplier_is_returned_as_it_is_for_any_season():
    cfg = brandm.with_season(svc._cfg(), "F/W 22")
    got, problem = brandm.costed(cfg, ["any.pdf"])
    assert problem is None and got is cfg


def test_a_season_map_takes_the_runs_season():
    got, problem = brandm.costed(svc._cfg(cost_multiplier=dict(MAP), season="F/W 26"), ["oc.pdf"])
    assert problem is None and got["cost_multiplier"] == 1.33


def test_a_season_the_map_does_not_list_holds_naming_the_seasons_it_does():
    got, problem = brandm.costed(svc._cfg(cost_multiplier=dict(MAP), season="S/S 26"), ["oc.pdf"])
    assert got is None and "S/S 26" in problem and "S/S 27, F/W 26" in problem


@pytest.mark.parametrize("name, want", [("MM6_SS27_MAIN_Order_Confirmation.pdf", 1.7),
                                        ("MM6_SS27_AVP_Order_Confirmation.pdf", 1.75),
                                        ("mm6 ss27 avp.pdf", 1.75)])
def test_a_session_map_takes_the_session_the_file_name_prints(name, want):
    got, problem = brandm.costed(svc._cfg(cost_multiplier=dict(SESSIONS), season="S/S 27"), [name])
    assert problem is None and got["cost_multiplier"] == want


@pytest.mark.parametrize("names", [["MM6_SS27_Order_Confirmation.pdf"], ["MM6_MAIN_AVP.pdf"],
                                   ["MM6_SS27_MAIN.pdf", "MM6_SS27_AVP.pdf"], ["MAINLINE_SS27.pdf"], []])
def test_a_session_map_holds_unless_the_file_names_print_exactly_one_session(names):
    got, problem = brandm.costed(svc._cfg(cost_multiplier=dict(SESSIONS), season="S/S 27"), names)
    assert got is None and "MAIN" in problem and "AVP" in problem


def test_a_config_loads_with_a_season_map_or_a_session_map():
    assert brandm.from_text(_text("{S/S 27: 1.37, F/W 26: 1.33}"), "s")["cost_multiplier"] == MAP
    assert brandm.from_text(_text("{S/S 27: {MAIN: 1.7, AVP: 1.75}}"), "s")["cost_multiplier"] == SESSIONS


@pytest.mark.parametrize("mult", ["{}", "{SS27: 1.5}", "{S/S 27: 0}", "{S/S 27: 25}", "{S/S 27: true}",
                                  "{S/S 27: {}}", "{S/S 27: {MAIN: 30}}", "{S/S 27: {'': 1.5}}",
                                  "{S/S 27: {MAIN: {X: 1}}}", "[1.5]", "true"])
def test_a_bad_cost_multiplier_fails_at_load(mult):
    with pytest.raises(brandm.BrandError, match="cost_multiplier"):
        brandm.from_text(_text(mult), "s")


def test_a_draft_for_a_season_the_map_lacks_is_refused_with_a_fail(tmp_path, oc_stub):
    po, _, checks = service.draft("oc.pdf", svc._catalog(tmp_path), svc._cfg(cost_multiplier={"F/W 26": 1.4}))
    assert po is None
    (c,) = [c for c in checks if c["Check"] == service.COST_CHECK]
    assert c["Result"] == "FAIL" and "S/S 27" in c["Detail"]


def test_a_draft_costs_at_the_seasons_multiplier(tmp_path, oc_stub):
    po, _, checks = service.draft("oc.pdf", svc._catalog(tmp_path), svc._cfg(cost_multiplier={"S/S 27": 2.0}))
    ws = openpyxl.load_workbook(io.BytesIO(po))["Sheet1"]
    head = [c.value for c in ws[1]]
    rows = [dict(zip(head, [c.value for c in r])) for r in ws.iter_rows(min_row=2)]
    assert rows and all(abs(float(r["Variant Cost"]) - 2.0 * float(r["Wholesale Price"])) < 0.011 for r in rows)
    assert not [c for c in checks if c["Check"] == service.COST_CHECK]


def test_finalize_costs_at_the_pos_season_from_a_map(tmp_path):
    z, checks, _ = service.finalize(svc._full_po(tmp_path), svc._catalog(tmp_path),
                                    svc._cfg(cost_multiplier={"S/S 27": 1.5, "F/W 26": 3.0}), when=svc.WHEN)
    assert z is not None and not service.fails(checks)
    assert any("Variant Cost = Wholesale x 1.5 " in c["Check"] for c in checks)


def test_finalize_holds_a_po_whose_season_the_map_lacks(tmp_path):
    z, checks, _ = service.finalize(svc._full_po(tmp_path), svc._catalog(tmp_path),
                                    svc._cfg(cost_multiplier={"F/W 26": 1.5}), when=svc.WHEN)
    assert z is None
    (c,) = [c for c in checks if c["Check"] == service.COST_CHECK]
    assert c["Result"] == "FAIL" and "S/S 27" in c["Detail"]


def test_the_cli_draft_holds_a_season_the_map_lacks_and_costs_one_it_lists(tmp_path, monkeypatch):
    import types
    import yaml
    from oc import cli
    monkeypatch.setattr(service, "adapter", lambda cfg: types.SimpleNamespace(parse_checked=lambda p: svc.base._docs()))
    cfg = {k: v for k, v in svc._cfg().items() if not k.startswith("_") and k != "season"}
    cfgp = tmp_path / "b.yaml"
    cfgp.write_text(yaml.safe_dump(dict(cfg, cost_multiplier={"F/W 26": 1.4})))
    args = ["draft", "--season", "S/S 27", "--oc", "oc.pdf", "--catalog", svc._catalog(tmp_path), "--brand", "x",
            "--brand-config", str(cfgp), "--out", str(tmp_path / "d.xlsx")]
    with pytest.raises(SystemExit, match="lists F/W 26, not S/S 27"):
        cli.main(args)
    cfgp.write_text(yaml.safe_dump(dict(cfg, cost_multiplier={"S/S 27": 2.0})))
    cli.main(args)
    ws = openpyxl.load_workbook(tmp_path / "d.xlsx")["Sheet1"]
    head = [c.value for c in ws[1]]
    rows = [dict(zip(head, [c.value for c in r])) for r in ws.iter_rows(min_row=2)]
    assert rows and all(abs(float(r["Variant Cost"]) - 2.0 * float(r["Wholesale Price"])) < 0.011 for r in rows)
