import pytest

import validator_core
import vendor_check as vc
from oc import vendors


def offline_known():
    return vc.build_known(validator_core.APPROVED_VENDORS, [], seed=set(),
                          provenance={"shopify": "live", "drive": "live"})


@pytest.fixture(autouse=True)
def no_real_secrets(monkeypatch):
    """No OC test reads a real key, store or Drive folder, or reaches the network. Streamlit copies top-level secrets
    into os.environ when st.secrets is first read, so the config keys are cleared and the secrets file is never
    opened. The known vendors are validator_core's fixed list, read when a check runs, and every lookup fails."""
    for name in vc.CONFIG_KEYS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(vc, "secrets_file", lambda path=None: {})
    monkeypatch.setattr(vc, "load_known", lambda cfg, **kw: offline_known())
    monkeypatch.setattr(vc, "refresh_drive", lambda known, cfg, **kw: known)
    monkeypatch.setattr(vc, "web_lookup", lambda vendor, cfg, **kw: vc.WebCheck(None, error="no network in tests"))
    monkeypatch.setattr(vc, "WEB_CACHE", vc.LookupCache())
    monkeypatch.setattr(vendors, "streamlit_checker", lambda: vendors.Checker({}))
