"""The validator's vendor check on `oc finalize`, so an OC can never carry an unknown or misspelt vendor into an import.

Every Vendor on a NEW or MERGE row (PU-new, PU-merge and PU-merge-new-sizes come from those rows, and so does the
delivery file) goes through vendor_check.check_vendors, as app.py's validate_vendors does:

  block: empty, a near-miss of a known vendor, or unknown and not confirmed online   -> FAIL, with its 'Did you mean'
  new: not in Shopify or the Drive PO folders, but found online as a brand           -> WARN
  the known list not read live, or the online check unavailable                      -> WARN (an unknown vendor blocks)

Same sources, Drive refresh before any search, cache, per-run cap and hourly/daily limits as the validator:
vendor_check's WEB_CACHE, WEB_HOURLY, WEB_DAILY and WEB_MAX_LOOKUPS_PER_RUN are module state, so the validator page
and the OC page share them within one Streamlit process.
"""
import os
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vendor_check as vc

CHECK = "Every Vendor is a known brand or a new one found online (the validator's vendor check)"
NEW_CHECK = "New vendor: not in Shopify or the Drive PO folders, found online as a brand"
LIST_CHECK = "Vendor list read live from Shopify and the Drive PO folders"
ONLINE_CHECK = "Online brand check available"
CHECKS = (CHECK, NEW_CHECK, LIST_CHECK, ONLINE_CHECK)


class Checker:
    """checker(df) -> (check_vendors results, known). `known` is a callable returning a vendor_check.Known."""

    def __init__(self, cfg, known=None):
        self.cfg = cfg
        self.known = known or (lambda: vc.load_known(cfg))

    def lookup(self, vendor):
        hit = vc.WEB_CACHE.get(vendor)
        if hit:
            return hit
        r = vc.web_lookup(vendor, self.cfg)
        vc.WEB_CACHE.put(vendor, r)
        return r

    def refresh(self, known):
        return vc.refresh_drive(known, self.cfg)

    def __call__(self, df):
        known = self.known()
        return vc.check_vendors(df, known, self.lookup, self.refresh, vc.WEB_CACHE.get), known


def default():
    """Outside Streamlit (python -m oc finalize): the app's secrets file, then the environment, as the builders."""
    return Checker(vc.config_from(vc.secrets_file(), os.environ))


class _Degraded(Exception):
    pass


_page = {}


def streamlit_checker():
    """The OC page's checker: config from the environment then st.secrets, and the known list cached as app.py
    caches it (a fully live list 24h, a fallback 10 minutes)."""
    import streamlit as st
    if not _page:
        def config():
            return vc.config_from(os.environ, st.secrets)

        @st.cache_data(ttl=10 * 60, show_spinner=False)
        def oc_known_vendors_recent():
            return vc.load_known(config())

        @st.cache_data(ttl=24 * 3600, show_spinner=False)
        def oc_known_vendors_complete():
            known = oc_known_vendors_recent()
            if known.degraded:
                raise _Degraded
            return known

        def known():
            try:
                return oc_known_vendors_complete()
            except _Degraded:
                return oc_known_vendors_recent()

        _page.update(config=config, known=known)
    return Checker(_page["config"](), _page["known"])


def _rows(rows):
    return ", ".join(map(str, rows[:10])) + (" and more" if len(rows) > 10 else "")


def checks(po_rows, checker):
    """Check rows for the PO rows (dicts carrying '_row', the PO sheet row) that become output rows."""
    if not po_rows:
        return []
    df = pd.DataFrame({"Vendor": [r.get("Vendor") for r in po_rows]}, index=[r["_row"] - 2 for r in po_rows])
    try:
        results, known = checker(df)
    except Exception as e:
        return [dict(Check=CHECK, Result="FAIL",
                     Detail=f"the vendor check could not run ({type(e).__name__}), so no vendor is confirmed")]
    out = []
    blocks = [(r, rows) for r, rows in results if r.status == "block"]
    for r, rows in blocks:
        out.append(dict(Check=CHECK, Result="FAIL", Detail=f"{r.message} (PO rows {_rows(rows)})"))
    if not blocks:
        out.append(dict(Check=CHECK, Result="PASS",
                        Detail=", ".join(vc.display_vendor(r.vendor) for r, _ in results)))
    for r, rows in results:
        if r.status == "new":
            out.append(dict(Check=NEW_CHECK, Result="WARN", Detail=f"{r.message} (PO rows {_rows(rows)})"))
    if known.degraded:
        note = "; ".join(f"{k}: {v}" for k, v in known.provenance.items() if v != "live")
        out.append(dict(Check=LIST_CHECK, Result="WARN",
                        Detail="Vendor list is incomplete, so a correct new brand may show as new or a misspelling "
                               f"may be missed. {note}"))
    for reason in dict.fromkeys(r.web_error for r, _ in results if r.web_error):
        out.append(dict(Check=ONLINE_CHECK, Result="WARN",
                        Detail=f"Online brand check unavailable ({reason}), so a vendor that is not in Shopify or "
                               "the Drive PO folders is blocked."))
    return out
