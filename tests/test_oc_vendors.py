"""The validator's vendor check on the OC finalize path. Fake vendors, no network (tests/conftest.py)."""
import os

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import test_oc_service as svc
import test_oc_page as pg
import vendor_check as vc
from oc import poxlsx, service, vendors

PAGE_CHECKER = vendors.streamlit_checker
LIVE = {"shopify": "live", "drive": "live"}
OUTAGE = {"shopify": "snapshot 2026-12-02 (LookupError: Shopify credentials not configured)",
          "drive": "not read (LookupError: DRIVE_SEASON_FOLDER_ID not set)"}


def _known(provenance=LIVE, drive=()):
    return vc.build_known(["MAISON MARGIELA", "RICK OWENS"], list(drive), seed=set(), provenance=provenance)


def _checker(provenance=LIVE):
    return vendors.Checker({}, known=lambda: _known(provenance))


def _po(tmp_path, new=None, merge=None):
    """svc._full_po (two NEW rows, two MERGE rows) with the NEW and/or MERGE rows' Vendor replaced."""
    _, rows = poxlsx.read_po(svc._full_po(tmp_path))
    out = []
    for r in rows:
        r = {k: v for k, v in r.items() if not k.startswith("_")}
        swap = new if r["Command"] == "NEW" else merge
        out.append(dict(r, Vendor=swap) if swap is not None else r)
    p = tmp_path / "vendor_po.xlsx"
    svc.base._hand_po(p, out)
    return str(p)


def _finalize(tmp_path, po, checker):
    return service.finalize(po, svc._catalog(tmp_path), svc._cfg(), when=svc.WHEN, vendors=checker)


def _named(calls):
    """config_from's arguments by name. Never assert on os.environ or st.secrets themselves: pytest's diff prints them."""
    import streamlit as st
    names = {id(os.environ): "environ", id(st.secrets): "st.secrets"}
    return [names.get(id(m), "{}" if isinstance(m, dict) and not m else "other") for c in calls for m in c] \
        if len(calls) == 1 else [f"{len(calls)} calls"]


def _vendor_rows(checks):
    return [c for c in checks if c["Check"] in vendors.CHECKS]


@pytest.fixture
def lookups(monkeypatch):
    asked = []

    def fake(found=None, suggestion=None, error=""):
        def lookup(vendor, cfg, **kw):
            asked.append(vendor)
            return vc.WebCheck(found, evidence=["www.ssense.com"] if found else [], suggestion=suggestion, error=error)
        monkeypatch.setattr(vc, "web_lookup", lookup)
        return asked
    return fake


def test_a_known_vendor_passes_and_the_files_are_made(tmp_path, lookups):
    asked = lookups(found=True)
    z, checks, _ = _finalize(tmp_path, _po(tmp_path), _checker())
    assert z is not None and not service.fails(checks)
    assert _vendor_rows(checks) == [dict(Check=vendors.CHECK, Result="PASS", Detail="MAISON MARGIELA")]
    assert asked == []


def test_a_misspelt_new_vendor_is_a_fail_with_did_you_mean_and_no_files(tmp_path, lookups):
    asked = lookups(found=True)
    z, checks, _ = _finalize(tmp_path, _po(tmp_path, new="MAISON MARGEILA"), _checker())
    assert z is None
    (fail,) = [c for c in service.fails(checks) if c["Check"] == vendors.CHECK]
    assert fail["Detail"] == ("'MAISON MARGEILA' is not a known vendor. Did you mean 'MAISON MARGIELA'? "
                              "(PO rows 2, 3)")
    assert asked == []   # a near-miss blocks without searching


def test_a_vendor_in_the_wrong_case_is_a_fail(tmp_path, lookups):
    lookups(found=True)
    z, checks, _ = _finalize(tmp_path, _po(tmp_path, new="Maison Margiela"), _checker())
    (fail,) = [c for c in service.fails(checks) if c["Check"] == vendors.CHECK]
    assert z is None and "Did you mean 'MAISON MARGIELA'?" in fail["Detail"]


def test_a_misspelt_vendor_on_merge_rows_only_is_a_fail(tmp_path, lookups):
    lookups(found=True)
    z, checks, _ = _finalize(tmp_path, _po(tmp_path, merge="RICK OWEN"), _checker())
    assert z is None
    (fail,) = [c for c in service.fails(checks) if c["Check"] == vendors.CHECK]
    assert "Did you mean 'RICK OWENS'?" in fail["Detail"] and fail["Detail"].endswith("(PO rows 4, 5)")


def test_an_unknown_vendor_not_found_online_is_a_fail(tmp_path, lookups):
    asked = lookups(found=False)
    z, checks, _ = _finalize(tmp_path, _po(tmp_path, new="QUORBLAX"), _checker())
    assert z is None and asked == ["QUORBLAX"]
    (fail,) = [c for c in service.fails(checks) if c["Check"] == vendors.CHECK]
    assert "couldn't be found online as a brand" in fail["Detail"]


def test_online_spelling_is_offered_as_did_you_mean(tmp_path, lookups):
    lookups(found=False, suggestion="QUORBLAX STUDIO")
    z, checks, _ = _finalize(tmp_path, _po(tmp_path, new="QUORBLAX"), _checker())
    (fail,) = [c for c in service.fails(checks) if c["Check"] == vendors.CHECK]
    assert z is None and "Did you mean 'QUORBLAX STUDIO'?" in fail["Detail"]


def test_a_new_vendor_found_online_is_a_warning_and_the_files_are_made(tmp_path, lookups):
    asked = lookups(found=True)
    z, checks, _ = _finalize(tmp_path, _po(tmp_path, new="QUORBLAX"), _checker())
    assert z is not None and not service.fails(checks) and asked == ["QUORBLAX"]
    (warn,) = [c for c in checks if c["Check"] == vendors.NEW_CHECK]
    assert warn["Result"] == "WARN"
    assert warn["Detail"] == ("'QUORBLAX' is a new vendor: not in Shopify or the Drive PO folders, but found online "
                              "as a brand (www.ssense.com). Check the spelling before importing. (PO rows 2, 3)")


def test_an_outage_warns_twice_and_blocks_an_unknown_vendor(tmp_path, lookups):
    lookups(error="Claude API unreachable")
    z, checks, _ = _finalize(tmp_path, _po(tmp_path, new="QUORBLAX"), _checker(OUTAGE))
    assert z is None
    (fail,) = [c for c in service.fails(checks) if c["Check"] == vendors.CHECK]
    assert "couldn't verify online that it's a brand" in fail["Detail"]
    warns = {c["Check"]: c["Detail"] for c in checks if c["Result"] == "WARN" and c["Check"] in vendors.CHECKS}
    assert warns[vendors.LIST_CHECK].startswith("Vendor list is incomplete, so a correct new brand may show as new "
                                                "or a misspelling may be missed. shopify: snapshot 2026-12-02")
    assert warns[vendors.ONLINE_CHECK] == ("Online brand check unavailable (Claude API unreachable), so a vendor that "
                                           "is not in Shopify or the Drive PO folders is blocked.")


def test_an_incomplete_list_warns_but_a_known_vendor_still_gets_its_files(tmp_path, lookups):
    lookups(error="Claude API unreachable")
    z, checks, _ = _finalize(tmp_path, _po(tmp_path), _checker(OUTAGE))
    assert z is not None and not service.fails(checks)
    assert [c["Check"] for c in checks if c["Result"] == "WARN" and c["Check"] in vendors.CHECKS] == [vendors.LIST_CHECK]


def test_the_drive_is_read_again_before_any_search(tmp_path, lookups, monkeypatch):
    asked = lookups(found=False)
    monkeypatch.setattr(vc, "refresh_drive", lambda known, cfg, **kw: vc.build_known(
        ["MAISON MARGIELA", "RICK OWENS"], ["Quorblax (PO)"], seed=set(), provenance=LIVE))
    z, checks, _ = _finalize(tmp_path, _po(tmp_path, new="QUORBLAX"), _checker())
    assert z is not None and asked == []


def test_a_lookup_is_cached_for_the_next_run(tmp_path, lookups):
    asked = lookups(found=True)
    _finalize(tmp_path, _po(tmp_path, new="QUORBLAX"), _checker())
    _finalize(tmp_path, _po(tmp_path, new="QUORBLAX"), _checker())
    assert asked == ["QUORBLAX"]


def test_the_per_run_cap_blocks_the_rest_unsearched(tmp_path, lookups):
    asked = lookups(found=True)
    po = [dict(_row=i + 2, Vendor=f"QUORBLAX {chr(65 + i)}{chr(65 + i)}") for i in range(vc.WEB_MAX_LOOKUPS_PER_RUN + 1)]
    out = vendors.checks(po, _checker())
    assert len(asked) == vc.WEB_MAX_LOOKUPS_PER_RUN
    (fail,) = [c for c in out if c["Result"] == "FAIL"]
    assert "Too many new vendors in one sheet" in fail["Detail"]


def test_a_checker_that_raises_is_one_fail_never_a_traceback(tmp_path):
    def broken(df):
        raise RuntimeError("boom")
    z, checks, _ = _finalize(tmp_path, _po(tmp_path), broken)
    assert z is None
    assert [c for c in service.fails(checks) if c["Check"] == vendors.CHECK] == [dict(
        Check=vendors.CHECK, Result="FAIL",
        Detail="the vendor check could not run (RuntimeError), so no vendor is confirmed")]


def test_the_command_line_default_reads_the_secrets_file_then_the_environment(tmp_path, monkeypatch):
    """No checker given (python -m oc finalize): the conftest's offline sources, so a misspelling still fails."""
    seen = []
    monkeypatch.setattr(vc, "config_from", lambda *m: seen.append(m) or {})
    z, checks, _ = service.finalize(_po(tmp_path, new="MAISON MARGEILA"), svc._catalog(tmp_path), svc._cfg(),
                                    when=svc.WHEN)
    assert z is None and [c for c in service.fails(checks) if c["Check"] == vendors.CHECK]
    assert _named(seen) == ["{}", "environ"]


def test_the_page_checker_reads_config_as_the_validator_does(monkeypatch):
    import streamlit as st
    seen = []
    monkeypatch.setattr(vc, "config_from", lambda *m: seen.append(m) or {})
    monkeypatch.setattr(vendors, "_page", {})
    checker = PAGE_CHECKER()
    assert isinstance(checker, vendors.Checker) and _named(seen) == ["environ", "st.secrets"]
    results, known = checker(pd.DataFrame({"Vendor": ["MAISON MARGIELA"]}))
    assert [r.status for r, _ in results] == ["ok"]


def test_the_page_escapes_vendor_text_in_its_errors_and_warnings(tmp_path, monkeypatch):
    at = pg._page_with_brand(tmp_path, monkeypatch, "adapter: otb\noc_label: MM\n")
    fail = dict(Check=vendors.CHECK, Result="FAIL",
                Detail="'**BOLD** [x](http://e.x)' is not a known vendor. Did you mean 'MAISON MARGIELA'? (PO rows 2)")
    warn = dict(Check=vendors.NEW_CHECK, Result="WARN", Detail="'<b>QUORBLAX</b>' is a new vendor (PO rows 3)")
    at.session_state["final"] = dict(zip=None, errors=pd.DataFrame(), file="x.zip", run="r", made_from="po.xlsx",
                                     checks=[fail, warn])
    at.run()
    assert not at.exception
    (err,) = [e.value for e in at.error if vendors.CHECK in e.value]
    assert err == f"**{vendors.CHECK}**: " + vc.markdown_escape(fail["Detail"])
    assert "\\*\\*BOLD\\*\\*" in err and "\\[x\\]\\(http" in err
    assert vc.markdown_escape(warn["Detail"]) in [w.value for w in at.warning]


def test_no_vendor_config_key_or_secrets_file_reaches_a_test():
    """Names only in the message: a failure here must never print a value."""
    leaked = [k for k in vc.CONFIG_KEYS if k in os.environ]
    assert not leaked, leaked
    assert vc.secrets_file() == {}
