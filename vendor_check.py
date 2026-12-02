"""Vendor check shared by app.py and builders/new_stock_create_po.py.

A PO's Vendor is checked against KNOWN vendors = Shopify vendors | Drive brand-folder names
| SEED_VENDORS, keeping only all-uppercase names and dropping NON_BRAND_VENDORS.

  exact match to a known vendor              -> ok
  not exact, but a near-miss of a known one  -> block, "did you mean X?"
  not known and not near anything            -> new (passes, with a visible warning)

Shopify is fetched live when credentials exist, else read from vendors_snapshot.json
(Shopify vendor names only; regenerate with tools/refresh_vendor_snapshot.py). Drive is read
live only, from the folder named by DRIVE_SEASON_FOLDER_ID, and is skipped when that is unset.
Folder aliases and ignored folder names come from VENDOR_FOLDER_MAP (a secret) or the
gitignored vendor_folder_map.local.json, never from this repo.
"""
import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
SNAPSHOT_PATH = REPO_ROOT / "vendors_snapshot.json"
LOCAL_FOLDER_MAP_PATH = REPO_ROOT / "vendor_folder_map.local.json"
SHOPIFY_API_VERSION = "2026-01"
SEASON_FOLDER_RE = re.compile(r"^(SS|FW|AW)\d{2}$")
HTTP_TIMEOUT = 20

# Union of the two hand-kept lists this module replaced (app.py and the builder), less
# "RICK OWENS x Moncler": not uppercase and not a Shopify vendor.
SEED_VENDORS = frozenset({
    "ADIDAS ORIGINALS", "ALAIA", "ALEXANDER MCQUEEN", "AMI PARIS", "AMIRI", "ANN DEMEULEMEESTER",
    "AUTRY", "BALENCIAGA", "BALMAIN", "CASABLANCA", "CFCL", "CHLOE", "DIESEL", "DOUBLET",
    "DOVER STREET MARKET", "DROLE DE MONSIEUR", "DSM KEI NINOMIYA", "EGONLAB", "ENTIRE STUDIOS",
    "FEAR OF GOD", "FEAR OF GOD ESSENTIALS", "FENG CHEN WANG", "GOSHA RUBCHINSKIY", "HOKA",
    "HOUSE OF ERRORS", "JIL SANDER", "JUUNJ", "KENZO", "KIDSUPER", "LEMAIRE", "LOEWE",
    "MAISON MARGIELA", "MAISON MIHARA YASUHIRO", "MARK GONG", "MM6 MAISON MARGIELA",
    "NOIR KEI NINOMIYA", "PALM ANGELS", "PHANTACI", "POST ARCHIVE FACTION", "REMAGINE",
    "REMAGINER", "REPRESENT", "RHUDE", "RICK OWENS", "RICK OWENS DRKSHDW",
    "SACAI", "SONG FOR THE MUTE", "STONE ISLAND", "TAION", "THUG CLUB", "UGG", "UNDERCOVER",
    "VEJA", "VOWELS", "WALD", "WALES BONNER", "WE11DONE", "WILLY CHAVARRIA", "WOOYOUNGMI", "Y-3",
})

# Shopify vendors that are not a supplier brand a PO can carry.
NON_BRAND_VENDORS = frozenset({
    "MARAIS",   # gift cards and test items
    "MIX",      # mixed-brand bucket
    "FREIGHT",  # delivery charge
    "JW",       # one stray product, not a brand; JWA is the vendor
})

_TRAILING_PAREN = re.compile(r"\s*\([^()]*\)\s*$")


def normalise(s):
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", str(s).upper()).split())


def compact(s):
    return normalise(s).replace(" ", "")


def max_distance(n):
    """Typos tolerated against a known vendor whose compact name has n characters."""
    if n <= 2:
        return 0
    if n <= 7:
        return 1
    if n <= 12:
        return 2
    return 3


def levenshtein(a, b):
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def near_misses(value, candidates):
    """Candidates within the edit distance their own length tolerates, closest first."""
    v = compact(value)
    hits = []
    for c in candidates:
        k = compact(c)
        d = levenshtein(v, k)
        if d <= max_distance(len(k)):
            hits.append((d, c))
    return [c for _, c in sorted(hits)]


def is_canonical(vendor):
    return vendor == vendor.upper() and vendor not in NON_BRAND_VENDORS


def folder_key(name):
    key = str(name).strip()
    while _TRAILING_PAREN.search(key):
        key = _TRAILING_PAREN.sub("", key)
    return " ".join(w for w in normalise(key).split() if not SEASON_FOLDER_RE.match(w))


def _shortens(words, other):
    """words is other with words dropped from the end or cut short: ANN D / ANN DEMEULEMEESTER."""
    return len(words) <= len(other) and words != other and all(
        o.startswith(w) for w, o in zip(words, other))


def map_drive_folders(folder_names, reference, folder_map=None):
    """Turn hand-typed Drive brand-folder names into vendor strings.

    reference is the canonical Shopify | seed set. A folder resolves to a reference vendor when
    it is the same name after normalisation (case, punctuation, spacing, a trailing
    parenthetical, a season code). A folder that is near, a word subset of, or a shortening of
    a reference vendor is rejected: it would otherwise add a second spelling beside the
    store's. Folders near each other are rejected together. folder_map supplies "aliases"
    (normalised folder name -> vendor list) and "ignore" (normalised folder names).
    Returns (vendors, rows) where rows explain every folder.
    """
    folder_map = folder_map or {}
    aliases = {normalise(k): [str(v) for v in vs] for k, vs in folder_map.get("aliases", {}).items()}
    ignore = {normalise(k) for k in folder_map.get("ignore", [])}
    by_compact = {}
    for r in sorted(reference):
        by_compact.setdefault(compact(r), r)
    rows, pending = [], {}
    for raw in sorted(set(folder_names)):
        key = folder_key(raw)
        if not key or key in ignore:
            rows.append({"folder": raw, "result": "ignored", "vendors": []})
            continue
        if key in aliases:
            rows.append({"folder": raw, "result": "alias", "vendors": aliases[key]})
            continue
        if compact(key) in by_compact:
            rows.append({"folder": raw, "result": "matched", "vendors": [by_compact[compact(key)]]})
            continue
        near = near_misses(key, reference)
        words = key.split()
        contains = [r for r in reference
                    if set(words) < set(normalise(r).split()) or set(normalise(r).split()) < set(words)
                    or _shortens(words, normalise(r).split())]
        if near or contains:
            rows.append({"folder": raw, "result": "rejected: disagrees with store vendor",
                         "vendors": [], "store": list(dict.fromkeys(near + sorted(contains)))[:3]})
            continue
        pending.setdefault(compact(key), (key, []))[1].append(raw)
    keys = [k for k, _ in pending.values()]
    for _, (key, raws) in sorted(pending.items()):
        rivals = [k for k in near_misses(key, keys) if compact(k) != compact(key)]
        for raw in raws:
            if rivals:
                rows.append({"folder": raw, "result": "rejected: conflicts with folder",
                             "vendors": [], "store": rivals[:3]})
            else:
                rows.append({"folder": raw, "result": "drive-only", "vendors": [key]})
    rows.sort(key=lambda r: r["folder"].lower())
    vendors = {v for r in rows for v in r["vendors"]}
    return vendors, rows


@dataclass
class Known:
    vendors: frozenset
    sources: dict
    drive_rows: list = field(default_factory=list)
    provenance: dict = field(default_factory=dict)

    @property
    def degraded(self):
        return any(v != "live" for v in self.provenance.values())


def build_known(shopify_vendors, drive_folders, seed=SEED_VENDORS, provenance=None, folder_map=None):
    shopify = [v for v in shopify_vendors if is_canonical(v)]
    seed = [v for v in seed if is_canonical(v)]
    drive_vendors, rows = map_drive_folders(drive_folders, set(shopify) | set(seed), folder_map)
    sources = {}
    for name, src in [(v, "shopify") for v in shopify] + \
                     [(v, "drive") for v in drive_vendors if is_canonical(v)] + [(v, "seed") for v in seed]:
        sources.setdefault(name, set()).add(src)
    return Known(frozenset(sources), sources, rows, dict(provenance or {}))


@dataclass
class VendorResult:
    vendor: str
    status: str
    suggestions: list
    message: str


def check_vendor(value, known):
    vendor = "" if value is None else str(value).strip()
    if vendor.lower() in ("", "nan", "none", "<na>", "nat"):
        return VendorResult(vendor, "block", [], "Vendor is empty.")
    if vendor in known.vendors:
        return VendorResult(vendor, "ok", [], "")
    near = near_misses(vendor, known.vendors)
    if near:
        return VendorResult(vendor, "block", near[:3],
                            f"'{vendor}' is not a known vendor. Did you mean '{near[0]}'?")
    return VendorResult(vendor, "new", [],
                        f"'{vendor}' is a new vendor: not in Shopify, the Drive PO folders or "
                        "the seed list. Check the spelling before importing.")


def check_vendors(df, known):
    """One VendorResult per distinct Vendor value, with the Excel rows it appears on."""
    out = {}
    col = df["Vendor"] if "Vendor" in df.columns else [None] * len(df)
    for idx, value in zip(df.index, col):
        r = check_vendor(value, known)
        out.setdefault(r.vendor, (r, []))[1].append(idx + 2)
    return list(out.values())


# ---------------- sources ----------------

def load_snapshot(path=SNAPSHOT_PATH):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _http_json(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
        return json.loads(r.read())


def _shopify_token(cfg, store):
    if cfg.get("SHOPIFY_ADMIN_TOKEN"):
        return cfg["SHOPIFY_ADMIN_TOKEN"]
    body = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": cfg["SHOPIFY_CLIENT_ID"],
        "client_secret": cfg["SHOPIFY_CLIENT_SECRET"],
    }).encode()
    return _http_json(f"https://{store}/admin/oauth/access_token", body,
                      {"Content-Type": "application/x-www-form-urlencoded"})["access_token"]


def fetch_shopify_vendors(cfg, http_json=_http_json):
    store = str(cfg.get("SHOPIFY_STORE", "")).replace("https://", "").rstrip("/")
    if not store or not (cfg.get("SHOPIFY_ADMIN_TOKEN")
                         or (cfg.get("SHOPIFY_CLIENT_ID") and cfg.get("SHOPIFY_CLIENT_SECRET"))):
        raise LookupError("Shopify credentials not configured")
    token = _shopify_token(cfg, store)
    url = f"https://{store}/admin/api/{cfg.get('SHOPIFY_API_VERSION', SHOPIFY_API_VERSION)}/graphql.json"
    query = "{ shop { productVendors(first: 250) { nodes pageInfo { hasNextPage } } } }"
    resp = http_json(url, json.dumps({"query": query}).encode(),
                     {"Content-Type": "application/json", "X-Shopify-Access-Token": token})
    if resp.get("errors"):
        raise RuntimeError(f"Shopify returned errors: {str(resp['errors'])[:200]}")
    pv = resp["data"]["shop"]["productVendors"]
    if pv["pageInfo"]["hasNextPage"]:
        raise RuntimeError("Shopify has more than 250 vendors; productVendors cannot page past them")
    return sorted(set(pv["nodes"]))


def _drive_session(sa_info):
    from google.oauth2 import service_account
    from google.auth.transport.requests import AuthorizedSession
    creds = service_account.Credentials.from_service_account_info(
        dict(sa_info), scopes=["https://www.googleapis.com/auth/drive.readonly"])
    return AuthorizedSession(creds)


def _drive_children(session, parent):
    out, token = [], None
    while True:
        params = {"q": f"'{parent}' in parents and mimeType='application/vnd.google-apps.folder' "
                       "and trashed=false",
                  "fields": "nextPageToken,files(id,name)", "pageSize": 1000,
                  "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if token:
            params["pageToken"] = token
        r = session.get("https://www.googleapis.com/drive/v3/files", params=params, timeout=HTTP_TIMEOUT)
        r.raise_for_status()
        body = r.json()
        out += body.get("files", [])
        token = body.get("nextPageToken")
        if not token:
            return out


def fetch_drive_folders(cfg, session_factory=_drive_session):
    """Names of the brand folders directly under each season folder (<root>/<SS26>/<brand>)."""
    root = cfg.get("DRIVE_SEASON_FOLDER_ID")
    if not root:
        raise LookupError("DRIVE_SEASON_FOLDER_ID not set")
    if cfg.get("gcp_service_account_error"):
        raise LookupError(cfg["gcp_service_account_error"])
    sa = cfg.get("gcp_service_account")
    if not sa:
        raise LookupError("Drive service account not configured")
    session = session_factory(sa)
    seasons = [f for f in _drive_children(session, root) if SEASON_FOLDER_RE.match(f["name"].strip())]
    if not seasons:
        raise RuntimeError("No season folders visible; is the folder shared with the service account?")
    return sorted({f["name"] for s in seasons for f in _drive_children(session, s["id"])})


CONFIG_KEYS = ("SHOPIFY_STORE", "SHOPIFY_ADMIN_TOKEN", "SHOPIFY_CLIENT_ID", "SHOPIFY_CLIENT_SECRET",
               "SHOPIFY_API_VERSION", "DRIVE_SEASON_FOLDER_ID", "gcp_service_account",
               "VENDOR_FOLDER_MAP")


def _as_mapping(value, name, cfg):
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        cfg[f"{name}_error"] = f"{name} is not valid JSON"
        return None


def config_from(*mappings):
    """Later mappings win. A mapping that raises on read (st.secrets with no file) is skipped."""
    cfg = {}
    for m in mappings:
        for k in CONFIG_KEYS:
            try:
                v = m.get(k) if hasattr(m, "get") else None
            except Exception:
                v = None
            if v:
                cfg[k] = v
    for k in ("gcp_service_account", "VENDOR_FOLDER_MAP"):
        if k in cfg:
            cfg[k] = _as_mapping(cfg[k], k, cfg)
            if cfg[k] is None:
                del cfg[k]
    return cfg


def folder_map_from(cfg, path=LOCAL_FOLDER_MAP_PATH):
    if cfg.get("VENDOR_FOLDER_MAP"):
        return dict(cfg["VENDOR_FOLDER_MAP"])
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def load_sources(cfg, snapshot=None, fetch_shopify=fetch_shopify_vendors, fetch_drive=fetch_drive_folders):
    """(shopify_vendors, drive_folders, provenance). Shopify falls back to the snapshot; Drive
    has no fallback and is simply absent when it cannot be read."""
    snap = load_snapshot() if snapshot is None else snapshot
    provenance = {}
    try:
        shopify = fetch_shopify(cfg)
        provenance["shopify"] = "live"
    except Exception as e:
        shopify = snap.get("shopify_vendors", [])
        where = f"snapshot {snap.get('generated_at', '?')}" if shopify else "seed list only"
        provenance["shopify"] = f"{where} ({type(e).__name__}: {str(e)[:120]})"
    try:
        drive = fetch_drive(cfg)
        provenance["drive"] = "live"
    except Exception as e:
        drive = []
        provenance["drive"] = f"not read ({type(e).__name__}: {str(e)[:120]})"
    return shopify, drive, provenance


def load_known(cfg, **kw):
    shopify, drive, provenance = load_sources(cfg, **kw)
    return build_known(shopify, drive, provenance=provenance, folder_map=folder_map_from(cfg))
