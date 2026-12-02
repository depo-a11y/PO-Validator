import ast
import json
import types
from pathlib import Path

import pandas as pd
import pytest

import vendor_check as vc

SHOPIFY = ["ANN DEMEULEMEESTER", "HOKA", "RICK OWENS", "RICK OWENS DRKSHDW", "UGG", "Y-3", "LOEWE",
           "KENZO", "SACAI", "TAION", "VEJA", "KIDSUPER", "MAISON MIHARA YASUHIRO", "FEAR OF GOD",
           "FEAR OF GOD ESSENTIALS", "Balenciaga", "BALENCIAGA", "Freight", "8Bit", "MARAIS", "MIX"]
FOLDER_MAP = {"aliases": {"Zx": ["MAISON MIHARA YASUHIRO"], "Qq Holdings": []}, "ignore": ["Office Stuff"]}


@pytest.fixture
def known():
    return vc.build_known(SHOPIFY, ["Quorblax (PO)", "Rick Owens (PO)", "ZX (PO)", "Office Stuff"],
                          seed=set(), folder_map=FOLDER_MAP)


def status(value, known):
    return vc.check_vendor(value, known).status


def test_exact_vendor_passes(known):
    assert vc.check_vendor("RICK OWENS", known) == vc.VendorResult("RICK OWENS", "ok", [], "")


def test_rick_owen_is_blocked_with_suggestion(known):
    r = vc.check_vendor("RICK OWEN", known)
    assert r.status == "block"
    assert r.suggestions[0] == "RICK OWENS"
    assert "Did you mean 'RICK OWENS'?" in r.message


def test_ann_demeulemester_is_blocked(known):
    r = vc.check_vendor("ANN DEMEULEMESTER", known)
    assert (r.status, r.suggestions[0]) == ("block", "ANN DEMEULEMEESTER")


def test_casing_and_punctuation_differences_block(known):
    assert vc.check_vendor("Rick Owens", known).suggestions == ["RICK OWENS"]
    assert vc.check_vendor("Y3", known).suggestions == ["Y-3"]
    assert status("rick  owens", known) == "block"


def test_genuinely_new_vendor_passes_with_warning(known):
    r = vc.check_vendor("ZEPHYRINE", known)
    assert r.status == "new"
    assert "new vendor" in r.message


@pytest.mark.parametrize("value,expected", [
    ("LOEW", "LOEWE"), ("KENZ", "KENZO"), ("SACA", "SACAI"), ("TAIO", "TAION"),
    ("VEJ", "VEJA"), ("UGGS", "UGG"), ("UGH", "UGG"), ("HOKO", "HOKA"), ("HOKE", "HOKA"),
    ("UG", "UGG"), ("KIDSUP", "KIDSUPER")])
def test_short_names_block_one_typo_off_a_known_vendor(known, value, expected):
    r = vc.check_vendor(value, known)
    assert (r.status, r.suggestions[0]) == ("block", expected)


@pytest.mark.parametrize("value", ["UNIQ", "VALENTINO", "Y-4", "BOSS", "ZARA"])
def test_genuinely_different_short_names_pass_as_new(known, value):
    assert status(value, known) == "new"


def test_two_character_vendor_tolerates_no_typo(known):
    assert status("Y-4", known) == "new" and status("Y3", known) == "block"


def test_short_names_still_match_exactly(known):
    assert [status(v, known) for v in ("UGG", "HOKA", "Y-3", "VEJA")] == ["ok"] * 4


def test_mixed_case_shopify_vendor_blocks_with_uppercase_suggestion(known):
    r = vc.check_vendor("Balenciaga", known)
    assert (r.status, r.suggestions) == ("block", ["BALENCIAGA"])


def test_mixed_case_shopify_vendor_without_uppercase_twin_is_unknown(known):
    assert "8Bit" not in known.vendors and "8BIT" not in known.vendors
    assert status("8Bit", known) == "new"


@pytest.mark.parametrize("value", ["MARAIS", "MIX", "Freight", "FREIGHT"])
def test_non_brand_vendors_are_not_known(known, value):
    assert value not in known.vendors
    assert status(value, known) != "ok"


def test_seed_entries_must_be_uppercase():
    k = vc.build_known([], [], seed={"ACME", "Acme x Other"})
    assert k.vendors == {"ACME"}


def test_drive_only_brand_passes_clean(known):
    assert vc.check_vendor("QUORBLAX", known).status == "ok"
    assert known.sources["QUORBLAX"] == {"drive"}


def test_drive_alias_and_ignore_come_from_folder_map(known):
    assert known.sources["MAISON MIHARA YASUHIRO"] == {"shopify", "drive"}
    assert "ZX" not in known.vendors and "OFFICE STUFF" not in known.vendors
    plain = vc.build_known(SHOPIFY, ["ZX (PO)", "Office Stuff"], seed=set())
    assert {"ZX", "OFFICE STUFF"} <= plain.vendors


@pytest.mark.parametrize("value", ["", "   ", None, float("nan"), pd.NA])
def test_empty_vendor_blocks(known, value):
    assert status(value, known) == "block"


def test_nan_cell_from_excel_blocks(known):
    df = pd.DataFrame({"Vendor": ["RICK OWENS", None]})
    (ok, ok_rows), (bad, bad_rows) = vc.check_vendors(df, known)
    assert (ok.status, ok_rows, bad.status, bad_rows) == ("ok", [2], "block", [3])


def test_check_vendors_groups_rows(known):
    df = pd.DataFrame({"Vendor": ["RICK OWEN", "RICK OWENS", "RICK OWEN", "ZEPHYRINE"]})
    got = {r.vendor: (r.status, rows) for r, rows in vc.check_vendors(df, known)}
    assert got == {"RICK OWEN": ("block", [2, 4]), "RICK OWENS": ("ok", [3]), "ZEPHYRINE": ("new", [5])}


def test_near_vendors_of_each_other_both_known_pass():
    k = vc.build_known(["REMAGINE"], [], seed={"REMAGINER"})
    assert status("REMAGINE", k) == status("REMAGINER", k) == "ok"
    assert status("REMAGIN", k) == "block"


# ---------- Drive folder mapping ----------

def rows_by_folder(folders, reference, folder_map=None):
    _, rows = vc.map_drive_folders(folders, reference, folder_map)
    return {r["folder"]: (r["result"], r["vendors"]) for r in rows}


def test_folder_parentheticals_and_spacing_resolve_to_store_string():
    got = rows_by_folder(["Juun.J", "Vowels (Foo) (PO)", "Thug Club "], {"JUUNJ", "VOWELS", "THUG CLUB"})
    assert got == {"Juun.J": ("matched", ["JUUNJ"]), "Vowels (Foo) (PO)": ("matched", ["VOWELS"]),
                   "Thug Club ": ("matched", ["THUG CLUB"])}


def test_folder_near_a_store_vendor_is_rejected_not_added():
    vendors, rows = vc.map_drive_folders(["Rick Owen (PO)", "Ann D FW26"], {"RICK OWENS", "ANN DEMEULEMEESTER"})
    assert vendors == set()
    assert rows[1]["result"].startswith("rejected") and rows[1]["store"] == ["RICK OWENS"]


def test_folder_that_is_a_word_subset_of_a_store_vendor_is_rejected():
    vendors, rows = vc.map_drive_folders(["Acme (PO)"], {"ACME ORIGINALS"})
    assert vendors == set() and rows[0]["store"] == ["ACME ORIGINALS"]


def test_folders_near_each_other_are_both_rejected():
    vendors, _ = vc.map_drive_folders(["Zorbanta", "Zorbenta", "Quorblax"], set())
    assert vendors == {"QUORBLAX"}


def test_slash_folder_matches_store_vendor():
    got = rows_by_folder(["Rick Owens / DRKSHDW"], {"RICK OWENS", "RICK OWENS DRKSHDW"})
    assert got == {"Rick Owens / DRKSHDW": ("matched", ["RICK OWENS DRKSHDW"])}


def test_season_code_in_folder_name_is_dropped():
    assert rows_by_folder(["Quorblax FW26"], set()) == {"Quorblax FW26": ("drive-only", ["QUORBLAX"])}


# ---------- sources and fallback ----------

SNAP = {"generated_at": "2026-12-02", "shopify_vendors": ["RICK OWENS"]}


def boom(cfg):
    raise TimeoutError("network down")


def test_fetch_failures_fall_back_and_mark_degraded():
    k = vc.load_known({}, snapshot=SNAP, fetch_shopify=boom, fetch_drive=boom)
    assert "RICK OWENS" in k.vendors and k.degraded
    assert k.provenance["shopify"].startswith("snapshot 2026-12-02 (TimeoutError")
    assert k.provenance["drive"].startswith("not read (TimeoutError")


def test_no_credentials_and_no_snapshot_still_has_seed():
    k = vc.load_known({}, snapshot={})
    assert "RICK OWENS DRKSHDW" in k.vendors and k.provenance["shopify"].startswith("seed list only")


def test_live_sources_win_and_are_not_degraded():
    k = vc.load_known({}, snapshot=SNAP, fetch_shopify=lambda c: ["NEW BRAND"], fetch_drive=lambda c: [])
    assert "NEW BRAND" in k.vendors
    assert k.provenance == {"shopify": "live", "drive": "live"} and not k.degraded


def test_committed_snapshot_holds_shopify_vendors_only():
    snap = vc.load_snapshot()
    assert set(snap) == {"generated_at", "shopify_vendors"} and len(snap["shopify_vendors"]) > 50


def test_fetch_shopify_vendors_reads_nodes_and_refuses_partial_list():
    cfg = {"SHOPIFY_STORE": "x.myshopify.com", "SHOPIFY_ADMIN_TOKEN": "t"}
    page = lambda more: (lambda url, data, headers: {"data": {"shop": {"productVendors": {
        "nodes": ["B", "A", "A"], "pageInfo": {"hasNextPage": more}}}}})
    assert vc.fetch_shopify_vendors(cfg, http_json=page(False)) == ["A", "B"]
    with pytest.raises(RuntimeError):
        vc.fetch_shopify_vendors(cfg, http_json=page(True))
    with pytest.raises(LookupError):
        vc.fetch_shopify_vendors({})


class FakeDrive:
    def __init__(self, tree):
        self.tree = tree

    def get(self, url, params, timeout):
        parent = params["q"].split("'")[1]
        files = [{"id": n, "name": n} for n in self.tree.get(parent, [])]
        return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"files": files})


def test_fetch_drive_folders_reads_season_children_only():
    tree = {"root": ["SS27", "FW26", "Old Seasons"], "SS27": ["Quorblax (PO)", "Prospects"],
            "FW26": ["Rick Owens"], "Prospects": ["Zorbanta"], "Old Seasons": ["Old"]}
    cfg = {"gcp_service_account": {"x": 1}, "DRIVE_SEASON_FOLDER_ID": "root"}
    got = vc.fetch_drive_folders(cfg, session_factory=lambda sa: FakeDrive(tree))
    assert got == ["Prospects", "Quorblax (PO)", "Rick Owens"]
    with pytest.raises(RuntimeError):
        vc.fetch_drive_folders(cfg, session_factory=lambda sa: FakeDrive({}))


def test_drive_is_skipped_without_folder_id():
    called = []
    with pytest.raises(LookupError, match="DRIVE_SEASON_FOLDER_ID"):
        vc.fetch_drive_folders({"gcp_service_account": {"x": 1}}, session_factory=called.append)
    assert called == []


def test_config_from_reads_json_and_skips_broken_sources():
    class Broken:
        def get(self, k):
            raise FileNotFoundError("no secrets.toml")
    cfg = vc.config_from(Broken(), {"gcp_service_account": json.dumps({"type": "service_account"}),
                                    "SHOPIFY_STORE": "s"})
    assert cfg == {"gcp_service_account": {"type": "service_account"}, "SHOPIFY_STORE": "s"}


def test_malformed_service_account_json_falls_back_not_crashes():
    cfg = vc.config_from({"gcp_service_account": "{not json", "DRIVE_SEASON_FOLDER_ID": "root"})
    assert "gcp_service_account" not in cfg
    k = vc.load_known(cfg, snapshot=SNAP, fetch_shopify=boom)
    assert k.provenance["drive"] == "not read (LookupError: gcp_service_account is not valid JSON)"


def test_folder_map_from_secret_then_local_file(tmp_path):
    local = tmp_path / "map.json"
    local.write_text(json.dumps({"aliases": {"A": ["B"]}}))
    assert vc.folder_map_from({}, path=local) == {"aliases": {"A": ["B"]}}
    assert vc.folder_map_from({"VENDOR_FOLDER_MAP": {"ignore": ["X"]}}, path=local) == {"ignore": ["X"]}
    assert vc.folder_map_from({}, path=tmp_path / "missing.json") == {}


# ---------- app.py and builder wiring ----------

def test_app_validate_vendors_stops_on_block_and_passes_new(monkeypatch, known):
    import app
    monkeypatch.setattr(app, "known_vendors", lambda: known)
    stopped = []
    monkeypatch.setattr(app.st, "stop", lambda: stopped.append(True) or (_ for _ in ()).throw(SystemExit))
    warned = []
    monkeypatch.setattr(app.st, "warning", lambda m: warned.append(m))
    app.validate_vendors(pd.DataFrame({"Vendor": ["RICK OWENS", "ZEPHYRINE"]}))
    assert not stopped and "ZEPHYRINE" in warned[0]
    with pytest.raises(SystemExit):
        app.validate_vendors(pd.DataFrame({"Vendor": ["RICK OWEN"]}))
    assert stopped


def test_app_warns_when_vendor_list_is_degraded(monkeypatch):
    import app
    degraded = vc.load_known({}, snapshot=SNAP, fetch_shopify=boom, fetch_drive=boom)
    monkeypatch.setattr(app, "known_vendors", lambda: degraded)
    warned = []
    monkeypatch.setattr(app.st, "warning", lambda m: warned.append(m))
    app.validate_vendors(pd.DataFrame({"Vendor": ["RICK OWENS"]}))
    assert len(warned) == 1 and "incomplete" in warned[0] and "TimeoutError" in warned[0]


def test_app_caches_a_degraded_list_only_briefly(monkeypatch):
    import app
    calls = []

    def fake_load(cfg):
        calls.append(1)
        return vc.Known(frozenset(), {}, [], {"shopify": "snapshot", "drive": "live"})
    monkeypatch.setattr(app.vendor_check, "load_known", fake_load)
    app._known_vendors_recent.clear()
    app._known_vendors_complete.clear()
    assert app.known_vendors().degraded and app.known_vendors().degraded
    assert len(calls) == 1
    app._known_vendors_recent.clear()
    app.known_vendors()
    assert len(calls) == 2


def builder_validate_vendors(monkeypatch, known):
    src = Path(__file__).with_name("builders").joinpath("new_stock_create_po.py").read_text()
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "validate_vendors")
    import os
    import sys
    ns = {"vendor_check": types.SimpleNamespace(load_known=lambda cfg: known, config_from=vc.config_from,
                                                check_vendors=vc.check_vendors),
          "os": os, "sys": sys}
    exec(compile(ast.Module([fn], []), "builder", "exec"), ns)
    return ns["validate_vendors"]


def test_builder_validate_vendors_exits_on_block_and_passes_new(monkeypatch, known, capsys):
    validate = builder_validate_vendors(monkeypatch, known)
    validate(pd.DataFrame({"Vendor": ["RICK OWENS", "ZEPHYRINE"]}))
    out = capsys.readouterr().out
    assert "NEW VENDOR" in out and "ZEPHYRINE" in out and "passed" in out
    with pytest.raises(SystemExit):
        validate(pd.DataFrame({"Vendor": ["RICK OWEN"]}))
    assert "Did you mean 'RICK OWENS'?" in capsys.readouterr().out


def test_builder_warns_when_vendor_list_is_degraded(monkeypatch, capsys):
    degraded = vc.load_known({}, snapshot=SNAP, fetch_shopify=boom, fetch_drive=boom)
    builder_validate_vendors(monkeypatch, degraded)(pd.DataFrame({"Vendor": ["RICK OWENS"]}))
    assert "Vendor list incomplete" in capsys.readouterr().out
