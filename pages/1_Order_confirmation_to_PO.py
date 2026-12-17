"""Order confirmation (OC) PDF -> draft PO -> upload and delivery files, for a buyer with no command line.

The work is done by oc/service.py; this file is only the page around it. Uploads are
kept in st.session_state so Step 2 reuses the brand and catalog from Step 1, and are
written to a temporary folder only while a step runs.
"""
import csv
import hashlib
import io
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from oc import brand as brandm, catalog as catm, service, vendors as vendorsm  # noqa: E402
from oc.agent import explain as explainm  # noqa: E402
from oc.agent import describe as describem  # noqa: E402
from oc.cartorder import REFUSED_CHECK  # noqa: E402

st.set_page_config(page_title="Order confirmation to PO", layout="wide")

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FILL = {"FAIL": "#FFC7CE", "WARN": "#FFEB9C", "PASS": "#C6EFCE"}
ORDER = {"FAIL": 0, "WARN": 1, "PASS": 2, "INFO": 3}
UPLOAD = "Upload a brand .yaml file"
AI_BOX = "Read the OC with AI (for a layout the tool does not know)"
AI_HELP = ("Tick this only when this brand's OC comes back with 'no order confirmations found' because its layout "
           "changed. The PDF is sent to Anthropic's AI service, which reads it; the same checks then decide whether "
           "the reading is used. It takes a minute or more and costs up to a few dollars for a long OC.")
NOT_LISTED = """The tool needs a brand config before it can read that brand's order confirmations. Colwyn makes it \
from example.yaml. Send him one of the brand's order confirmations and ask for one. It holds:

- the vendor, exactly as on the approved vendor list
- the SKU prefix of new products for each season half (S/S, F/W), derived from the brand's live SKUs (the season \
itself is picked on this page for each order)
- the cost multiplier and the cost currency
- the margin floor
- the reader: the built-in one if the brand's OCs are one of the known layouts (Margiela/MM6, AD Milano, \
adidas, Fear of God, THUG CLUB proforma invoices `thugclub`, a JOOR order print `joor`, the "#3xxxxxx" ordering \
platform `p3m`: Willy Chavarria, Gosha Rubchinskiy, Maison MIHARA YASUHIRO, Amiri, the Palm Angels distributor's \
order confirmations `sportlux`), `adapter: sheet` with a \
`sheet:` column mapping if the brand sends its OC as a spreadsheet, else `adapter: ai`, so they are read by AI
- `adapter: richemont` for Richemont's order confirmations (Alaïa), with `oc_customer`: Marais's Customer Number on them
- `oc_supplier`: the company name printed on the brand's OCs, for joor the brand contact's email domain (and \
`oc_label` for an issuer with several labels)
- `join_key` and `colour_codes`: how the store's manufacture code is built from an OC line"""
AI_CAP = 10
CAP_MSG = (f"This browser session has used its {AI_CAP} AI reads. Each one is paid for; ask Colwyn if you need "
           "more.")
NO_SUPPLIER = "The AI reader is off for this brand: ask Colwyn to add oc_supplier to this brand's config."
TITLES_BOX = "Draft NEW titles and colour words with AI (check every one)"
TITLES_HELP = ("AI drafts each new product's name, colour words and colour family from the catalog, the cart and past "
               "POs. It replaces only values the tool could not take from the live catalog (red or amber), and every "
               "value it drafts is amber in the draft: check each one. A red cell Step 2 would refuse (a code in a "
               "title, a blank colour family) stays red, with the AI's suggestion in the Review sheet. It never "
               "touches Type, prices, quantities or sizes. It costs cents to about a dollar per order confirmation.")
TITLES_SENDS = ("Ticking it sends to Anthropic, for each new product: its codes and OC line (product class, "
                "collection, gender, description, composition), the tool's Type, its cart row, and the titles, Types,"
                " statuses, colour names and colour families the catalog and past POs hold for its style and colour "
                "code. It also sends the brand's name and colour families, and up to 200 past-PO products of any "
                "style (code, Type, colour family, title) as examples. No prices, costs or quantities.")
DESCRIBE_BOX = "Write the NEW descriptions' prose with AI (check every one)"
DESCRIBE_HELP = ("The tool drafts every new product's description itself, beside the template body, in the draft's "
                 "Descriptions sheet: from the order confirmation, the cart, the live catalog's same style and fabric "
                 "product (its composition) and the Type, only what those say. AI adds the adjective, the second "
                 "sentence and feature bullets it still lacks, each one copied from that product's own description, "
                 "fabric name or composition, or dropped. It never writes the Composition line, Made in, the SKU, the "
                 "title, the Type or the brand. Every description is amber, and red where the composition is missing, "
                 "the title is red, or the title or the AI's text names a different kind of product than the Type: "
                 "check each one. Fix a title, Type, composition or Made in on the PO itself: Step 2 writes the "
                 "descriptions as PU-description with the PO's final values, to import after the products are created. "
                 "It costs cents to about a dollar per order confirmation.")
DESCRIBE_SENDS = describem.sends()
EXPLAIN_DRAFT_BUTTON = "Ask the AI what went wrong (sends the PDF's text to Anthropic)"
EXPLAIN_FINAL_BUTTON = "Ask the AI what went wrong (sends the PO rows the failing checks name to Anthropic)"
EXPLAIN_HEAD = "AI explanation (check it)"
# Per browser session, like AI_CAP for the AI reader, so a stuck rerun loop cannot spend without limit.
TITLES_CAP, EXPLAIN_CAP = 10, 20
DESCRIBE_CAP = 10
DESCRIBE_CAP_MSG = (f"AI description drafting is off: this browser session has used its {DESCRIBE_CAP} AI description "
                    "drafts. Each one is paid for; ask Colwyn if you need more.")
TITLES_CAP_MSG = (f"AI title drafting is off: this browser session has used its {TITLES_CAP} AI title drafts. Each "
                  "one is paid for; ask Colwyn if you need more.")
EXPLAIN_CAP_MSG = (f"No AI explanation: this browser session has used its {EXPLAIN_CAP} AI explanations. Each one is "
                   "paid for; ask Colwyn if you need more.")
S = st.session_state
SEASON_HELP = ("Every row of the draft carries this season, re-bought products included: PU-merge moves each re-bought "
               "product to it, and new SKUs take its two digits. Offered: the seasons this catalog's products carry, "
               "as the store writes them, and the two after the newest.")
EXPORTS_HELP = ("NuORDER's Order Data exports, every file of the season's MAIN and PRE folders. The order confirmation "
                "stays the authority for codes, sizes, quantities and prices: an export line on no uploaded order "
                "confirmation is never drafted, and where an export disagrees with it the confirmation's is used. "
                "What an export gives is amber, with its file and row in the Review sheet.")
OC_HELP = ("Every file of this order at once, when the brand sends one order as several (Alaïa sends ready-to-wear, "
           "bags and shoes apart): they are drafted as one PO, with one run of new SKUs. Each file is read and checked "
           "on its own, and files of another brand or customer, or one confirmation in two files, are refused.")
NO_SEASONS = ("This catalog export has no season in the store's spelling (S/S 27, F/W 26), so no season can be picked. "
              "Make the export again with the preset.")
CATALOG_HELP = (f'This morning\'s "{catm.EXPORT_PRESET}" export from Matrixify\'s All Jobs: it runs every night and '
                "holds every brand. Make a fresh one (about 90 minutes) only after an import today. For Margiela or "
                f'MM6, "{catm.BRAND_PRESET}" is faster, if it is in the list. If neither is there, ask Colwyn.')


# ---- helpers -------------------------------------------------------------------
def secret_brands():
    """(brands this viewer may use, why the saved brands are hidden, whether sign-in is set up)."""
    try:
        table, viewers, can_login = st.secrets.get("oc_brands"), st.secrets.get("oc_viewers"), "auth" in st.secrets
    except Exception:
        return {}, None, False
    email = st.user.get("email")
    brands, why = service.secret_brands_for(table, viewers, email)
    return brands, why, can_login and not email


def brand_options(saved):
    opts = {}
    for name, value in saved.items():
        opts[f"{name} (saved in the app)"] = ("secret", name, value)
    for name, path in brandm.local_configs().items():
        opts[f"{name} (on this computer)"] = ("file", name, path)
    opts[UPLOAD] = ("upload", None, None)
    return opts


def load_brand(kind, name, value):
    if kind == "secret":
        source = f"app secrets, [oc_brands] {name}"
        if isinstance(value, str):
            return brandm.from_text(value, source, name)
        return brandm.from_mapping(value, source, name)
    if kind == "file":
        return brandm.load(str(value))
    up_name, data = value
    return brandm.from_text(data.decode("utf-8"), f"uploaded file {up_name}", up_name.split(".")[0])


def upload_id(v):
    """A file's identity, its name and the md5 of its bytes (an upload or a (name, bytes) kept in the session);
    None for no file. The season pick is reset when one of these changes."""
    if v is None:
        return None
    if isinstance(v, list):   # several files: the order confirmation uploader takes every file of one order
        return tuple(upload_id(x) for x in v) or None
    name, data = v if isinstance(v, tuple) else (v.name, v.getvalue())
    return name, hashlib.md5(data).hexdigest()


def load_problem(e):
    """The loader's own words for an export the season box could not read, when they say what to fix: a missing column
    named with its Matrixify group, or a row with no product ID. None for an export with no season column (NO_SEASONS
    says it) or one that is not UTF-8 text."""
    return str(e) if isinstance(e, catm.CatalogError) and f"'{catm.SEASON}'" not in str(e) else None


def catalog_seasons(vendor):
    """(the seasons the uploaded catalog offers for the brand's vendor (catalog.offered_seasons), why it offers none:
    it holds no live product of the vendor, or it misses a column the draft needs), read once per upload and vendor.
    No brand, no seasons."""
    up = S.get("catalog")
    if not up or not vendor:
        return [], None
    key = (up[0], hashlib.md5(up[1]).hexdigest(), vendor)
    if S.get("season_opts", (None,))[0] != key:
        why = None
        try:
            text = io.TextIOWrapper(io.BytesIO(up[1]), encoding="utf-8-sig", newline="")
            opts = catm.read(text, vendor).offered_seasons()
        except catm.VendorError as e:
            opts, why = [], str(e)
        except (catm.CatalogError, UnicodeDecodeError, csv.Error):
            opts = []
            why = load_problem(sys.exc_info()[1])   # a missing column names itself and its group, as the draft would
        S["season_opts"] = (key, opts, why)
    return S["season_opts"][1:]


def save(folder, name, data):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    stem, ext = os.path.splitext(path)
    n = 1
    while os.path.exists(path):
        n += 1
        path = f"{stem} ({n}){ext}"
    Path(path).write_bytes(data)
    return path


def safe_name(name):
    return re.sub(r"[/\\\x00]", "_", os.path.basename(name)) or "file"


def checks_table(checks):
    df = pd.DataFrame(checks, columns=["Check", "Result", "Detail"])
    df["Detail"] = df["Detail"].astype(str)
    df = df.iloc[sorted(range(len(df)), key=lambda i: ORDER.get(df["Result"].iat[i], 9))]
    styled = df.style.map(lambda v: f"background-color: {FILL[v]}; color: #000" if v in FILL else "",
                          subset=["Result"])
    st.dataframe(styled, hide_index=True, width="stretch",
                 column_config={"Detail": st.column_config.TextColumn(width="large")})


def show_fails(checks):
    for c in service.fails(checks):
        detail = vendorsm.vc.markdown_escape(c["Detail"]) if c["Check"] in vendorsm.CHECKS else c["Detail"]
        st.error(f"**{c['Check']}**: {detail}")


def show_vendor_warnings(checks):
    for c in checks:
        if c["Check"] in vendorsm.CHECKS and c["Result"] == "WARN":
            st.warning(vendorsm.vc.markdown_escape(c["Detail"]))


def explain_or_note(explain, path, checks):
    """(the AI explanation of a refusal | None, a note | None), within this session's EXPLAIN_CAP."""
    if S.get("ai_explains", 0) >= EXPLAIN_CAP:
        return None, EXPLAIN_CAP_MSG
    e = explain(path, checks, cfg)
    if e is not None:
        S["ai_explains"] = S.get("ai_explains", 0) + 1
    return e, None


def offer_explanation(record, key, label, explain, filename, data_key):
    """Under a refusal, with a key: a button that asks the AI once (within the session cap) and keeps the answer.
    Never automatic: what is sent is whatever file was uploaded, which is often the wrong one. A draft from a
    spreadsheet OC or from the cart alone has no PDF to send, so it offers none."""
    if not agent or record.get("explain") or record.get("explain_note") or record.get(data_key) is None:
        return
    if brandm.hold_row(cfg):   # a config on hold: its refusal names the reason, and its files are never sent
        return
    if st.button(label, key=key):
        with tempfile.TemporaryDirectory(prefix="oc-explain-") as tmp:
            path = save(tmp, filename, record[data_key])
            record["explain"], record["explain_note"] = explain_or_note(explain, path, record["checks"])


def show_explanation(e, note=None):
    """The AI's explanation of a refusal, as plain text: never markdown, never a link."""
    if note:
        st.caption(note)
    if e is None:
        return
    st.markdown(f"**{EXPLAIN_HEAD}**")
    st.text(explainm.as_text(e))


def rows_label(rows):
    rows = sorted(set(int(r) for r in rows))
    out, start = [], rows[0]
    for a, b in zip(rows, rows[1:] + [None]):
        if b != a + 1:
            out.append(str(start) if start == a else f"{start}-{a}")
            start = b
    return ", ".join(out)


def _text(v):
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v)


def review_groups(review):
    """The Review sheet in three tables: red cells and amber cells that rest on evidence, one line per
    product, column and reason; and amber cells a house rule or the brand config filled, one line per
    column and reason (thousands of cells such as Vendor or Status on every row)."""
    df = review[review["Colour"].isin(["red", "amber"])].copy()
    df["Value"] = df["Value"].map(_text)
    df["Code"] = df["Code"].map(_text)
    rule = (df["Colour"] == "amber") & (df["Source"] == "rule")
    keys = ["Colour", "Code", "Column", "Value", "Why"]
    g = df[~rule].groupby(keys, sort=False)["Row"].agg(rows_label).reset_index().rename(columns={"Row": "PO rows"})
    g = g[["PO rows", "Code", "Column", "Value", "Why", "Colour"]]
    r = df[rule].groupby(["Column", "Why"], sort=False).agg(
        Rows=("Row", "size"), Values=("Value", lambda v: ", ".join(dict.fromkeys(v))[:120])).reset_index()
    return g[g["Colour"] == "red"].drop(columns="Colour"), g[g["Colour"] == "amber"].drop(columns="Colour"), r


def and_join(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


GROUP_COLS = {"Why": st.column_config.TextColumn(width="large"), "Value": st.column_config.TextColumn(width="medium")}


# ---- page ----------------------------------------------------------------------
st.title("Order confirmation to PO")
st.write(
    "Turns a brand's order confirmation (OC) into a draft PO. You check the draft in Excel, then this page "
    "turns the checked PO into the product upload files and the delivery file. Nothing on this page changes "
    "Shopify: it only makes files."
)

st.header("Brand and catalog")
col1, col2 = st.columns(2)
cfg = None
with col1:
    saved, hidden_why, offer_login = secret_brands()
    opts = brand_options(saved)
    labels = list(opts)
    # No brand until one is picked: a default would be the alphabetically first config, a brand nobody chose. The box
    # keeps its pick under its own key; an index from the session gave it a new identity after each pick, so a switch
    # took two picks. Streamlit drops a keyed box's state when the page is left, so the brand comes back from S.
    if S.get("brand_choice"):
        S.setdefault("w_brand_box", S["brand_choice"])
    choice = st.selectbox("Brand", labels, index=None, key="w_brand_box",
                          placeholder="Choose a brand",
                          help="The brand config holds the SKU prefixes, cost rule and past POs. The season is "
                               "picked below, for each order.")
    S["brand_choice"] = choice
    kind, name, value = opts[choice] if choice is not None else (None, None, None)
    if kind == "upload":
        up = st.file_uploader("Brand config (.yaml)", type=["yaml", "yml"], key="w_brand")
        if up is not None:
            S["brand_upload"] = (up.name, up.getvalue())
        elif S.get("brand_upload"):
            st.caption(f"Using {S['brand_upload'][0]}, uploaded earlier. Upload another to replace it.")
        value = S.get("brand_upload")
    if value is not None:
        try:
            cfg = load_brand(kind, name, value)
        except brandm.BrandError as e:
            st.error(f"This brand config cannot be used: {e}")
        except UnicodeDecodeError:
            st.error("This brand config is not a text (.yaml) file.")
    if cfg:
        st.caption(f"Brand config: {cfg['_path']}. {cfg['vendor']}.")
    if hidden_why:
        st.caption(f"Brands saved in the app are hidden: {hidden_why}. You can still upload a brand .yaml file.")
        if offer_login and st.button("Sign in to use the saved brands"):
            st.login()
    with st.expander("My brand is not in the list"):
        st.markdown(NOT_LISTED)
with col2:
    up = st.file_uploader("Catalog export (Matrixify Products CSV)", type=["csv"], key="w_catalog",
                          help=CATALOG_HELP)
    if up is not None:
        S["catalog"] = (up.name, up.getvalue())
    elif S.get("catalog"):
        st.caption(f"Using {S['catalog'][0]}, uploaded earlier. Upload another to replace it.")

# ---- step 1 --------------------------------------------------------------------
st.header("Step 1. Build the draft PO")
SHEET_TYPES = ["xls", "xlsx", "csv"]
is_sheet = bool(cfg) and cfg["adapter"] == "sheet"
oc_up = st.file_uploader("Order confirmation (the brand's spreadsheet: .xls, .xlsx or .csv; every file of the order)"
                         if is_sheet else "Order confirmation (PDF; every file of the order)",
                         type=SHEET_TYPES if is_sheet else ["pdf"], key="w_oc",
                         accept_multiple_files=True, help=OC_HELP)
can_cart = service.cart_supported()
cart_up = st.file_uploader(
    "Linesheet/cart export (optional, improves titles and colours; with no order confirmation yet, the cart is "
    "the order, UNCONFIRMED)", type=["xlsx"], key="w_cart",
    disabled=not can_cart, help=None if can_cart else "This version cannot read a linesheet yet.")
export_ups = st.file_uploader(
    "MAIN and PRE order exports (optional, several at once: the brand's order data .xlsx from its MAIN and PRE "
    "folders, for the names, gender, Types and colours the order confirmation does not print)", type=["xlsx"],
    accept_multiple_files=True, key="w_exports", help=EXPORTS_HELP)

# The season of the order: picked on every run, never read from the brand config (Colwyn, 2026-11-16), and only one
# the store already spells: the seasons the catalog's products carry and the two after the newest. A pick belongs to
# one brand, catalog and order: changing any of them clears it, so a pick never carries to another run.
pick_for = (S.get("brand_choice"),
            upload_id(S.get("brand_upload")) if kind == "upload" else None,
            upload_id(S.get("catalog")),
            upload_id(oc_up),
            upload_id(cart_up))
if S.get("season_for") != pick_for:
    S.pop("w_season", None)   # the box's own state, cleared before it is drawn: it starts empty again
    S["season_for"] = pick_for
season_opts, no_vendor = catalog_seasons(cfg and cfg["vendor"])
season = st.selectbox("Season of this order", season_opts, index=None, key="w_season", placeholder="Choose the season",
                      disabled=not season_opts, help=SEASON_HELP)
if no_vendor:
    st.error(no_vendor)
elif cfg and S.get("catalog") and not season_opts:
    st.error(NO_SEASONS)
if cfg and season:
    cfg = brandm.with_season(cfg, season)   # the run's config: every drafted row and new SKU takes this season
    shown = brandm.prefix_summary(cfg)
    prefix_note = brandm.prefix_mark(cfg)[1]
    if shown is None:
        st.error(f"{cfg['vendor']} has no SKU prefix for {season[:3]} seasons in its brand config (none could be "
                 f"derived from its live SKUs), so no draft can be made for {season}. Ask Colwyn.")
    elif prefix_note:
        st.warning(f"New SKUs for {season} start {shown}: {prefix_note}")
    else:
        st.caption(f"New SKUs for {season} start {shown}, as the brand config sets them.")

prior_up = st.file_uploader(
    "PO drafted from the cart (optional, once the order confirmation is here)", type=["xlsx"], key="w_prior",
    help="The PO this tool drafted from the cart before the order confirmation came. The new draft lists what the "
         "order confirmation changed (a Changes sheet) and carries the retail prices typed into it.")
hist_ups = st.file_uploader(
    "Past season POs (optional, used for Types and size runs)", type=["xlsx"], accept_multiple_files=True, key="w_hist",
    help="The brand's PO buy sheets from past seasons. If you add any, they replace the list in the brand config.")
if cfg:
    if hist_ups:
        st.caption(f"{len(hist_ups)} past season PO(s) uploaded. They replace the brand config's list.")
    else:
        note = service.plan_history(cfg)[1]
        (st.warning if note["Result"] == "WARN" else st.caption)(f"Past season POs: {note['Detail'].rstrip('.')}.")

use_ai = False
capped = S.get("ai_reads", 0) >= AI_CAP
if cfg and cfg["adapter"] == "ai":
    st.caption("This brand's order confirmations are always read by AI. Check every line's code, colour, sizes, "
               "quantities and price against the PDF.")
    if capped:
        st.error(CAP_MSG)
elif cfg and not is_sheet:   # the AI reader reads PDFs; a sheet brand's OC is a spreadsheet
    use_ai = st.checkbox(AI_BOX, value=False, key="w_ai", help=AI_HELP,
                         disabled=not cfg.get("oc_supplier") or capped)
    if not cfg.get("oc_supplier"):
        st.caption(NO_SUPPLIER)
    elif capped:
        st.caption(CAP_MSG)
    use_ai = use_ai and bool(cfg.get("oc_supplier")) and not capped
blocked = bool(cfg) and cfg["adapter"] == "ai" and capped
agent = service.agent_ready()
titles_capped = S.get("ai_title_runs", 0) >= TITLES_CAP
ai_titles = bool(cfg) and agent and st.checkbox(TITLES_BOX, value=False, key="w_ai_titles", help=TITLES_HELP,
                                                disabled=titles_capped)
if cfg and agent:
    st.caption(TITLES_SENDS)
if cfg and agent and titles_capped:
    st.caption(TITLES_CAP_MSG)
ai_titles = ai_titles and not titles_capped
describe_capped = S.get("ai_describe_runs", 0) >= DESCRIBE_CAP
ai_describe = bool(cfg) and agent and st.checkbox(DESCRIBE_BOX, value=False, key="w_ai_describe", help=DESCRIBE_HELP,
                                                  disabled=describe_capped)
if cfg and agent:
    st.caption(DESCRIBE_SENDS)
if cfg and agent and describe_capped:
    st.caption(DESCRIBE_CAP_MSG)
ai_describe = ai_describe and not describe_capped

need = [n for n, ok in (("a brand", cfg), ("the catalog export", S.get("catalog")),
                        ("the order confirmation (or, before it arrives, the cart)", oc_up or cart_up),
                        ("the season of this order", season)) if not ok]
if need:
    st.caption("To build the draft, add " + and_join(need) + ".")
build = False if blocked else st.button("Build draft PO", type="primary", disabled=bool(need))
if build:
    S.pop("draft", None)
    slow = " An AI read can take a few minutes." if use_ai or cfg["adapter"] == "ai" else ""
    with st.spinner("Reading the order confirmation and building the draft. This can take a minute." + slow):
        try:
            with tempfile.TemporaryDirectory(prefix="oc-page-") as tmp:
                hist_paths = [save(os.path.join(tmp, "history"), safe_name(f.name), f.getvalue())
                              for f in hist_ups or []]
                po, review, checks = service.draft(
                    [save(tmp, safe_name(f.name) if is_sheet or len(oc_up) > 1 else "oc.pdf", f.getvalue())
                     for f in oc_up] or None,
                    save(tmp, "catalog.csv", S["catalog"][1]), cfg,
                    cart_path=save(tmp, "cart.xlsx", cart_up.getvalue()) if cart_up else None,
                    history_paths=hist_paths or None, reader="ai" if use_ai else None,
                    prior_path=save(tmp, "prior.xlsx", prior_up.getvalue()) if prior_up and oc_up else None,
                    ai_titles=ai_titles, ai_describe=ai_describe,
                    order_exports=[save(os.path.join(tmp, "exports"), safe_name(f.name), f.getvalue())
                                   for f in export_ups or []] or None)
            if service.ai_read_sent(checks):
                S["ai_reads"] = S.get("ai_reads", 0) + service.ai_reads(checks)
            if service.titles_ran(checks):
                S["ai_title_runs"] = S.get("ai_title_runs", 0) + 1
            if service.describe_ran(checks):
                S["ai_describe_runs"] = S.get("ai_describe_runs", 0) + 1
            S["draft"] = dict(po=po, review=review, checks=checks, file=service.draft_file(cfg, checks),
                              made_from=f"{', '.join(f.name for f in oc_up) or cart_up.name} and {S['catalog'][0]}, "
                                        f"brand config {cfg['_path']}",
                              oc_pdf=(None if len(oc_up) > 1 else oc_up[0].getvalue())   # one PDF to explain
                              if po is None and oc_up and not is_sheet else None,
                              explain=None, explain_note=None)
        except Exception as e:
            st.error("Something went wrong building the draft. Send Colwyn the message below.")
            st.exception(e)

if S.get("draft"):
    d = S["draft"]
    st.caption(f"Draft built from {d['made_from']}.")
    rd = next((c for c in d["checks"] if c["Check"] == service.READER_CHECK), None)
    if rd:
        (st.warning if rd["Result"] == "WARN" else st.caption)(f"Order confirmation {rd['Detail']}")
    printed = next((c for c in d["checks"] if c["Check"] == service.PRINTED_CHECK and c["Result"] == "WARN"), None)
    if printed:
        st.warning(f"Season: {printed['Detail']}")
    if d["po"] is None:
        st.error("No draft was made. These problems are in the inputs, not in the sheet, so editing a draft "
                 "would not fix them. Check you picked the right brand and files. If you did, send Colwyn "
                 "the checks below.")
        show_fails(d["checks"])
        offer_explanation(d, "w_explain_draft", EXPLAIN_DRAFT_BUTTON, service.explain_draft, "oc.pdf", "oc_pdf")
        show_explanation(d.get("explain"), d.get("explain_note"))
    else:
        red_df, amber_df, rule_df = review_groups(d["review"])
        n_red, n_amber = len(red_df), len(amber_df)
        st.download_button("Download the draft PO (.xlsx)", d["po"], file_name=d["file"], mime=XLSX,
                           type="primary", on_click="ignore")
        st.info(f"Next: open the draft in Excel, fix every red cell ({n_red} values, listed below), check every "
                f"amber cell ({n_amber} values below, plus the house rules), save it, then upload it in Step 2. "
                "The Review sheet in the file says where each value came from. Retail prices of new products are "
                "blank unless the brand gave a retail price (RRP) in Australian dollars: type them in. Step 2 "
                "will not make the files until every new product has a price.")
        fixable = service.fails(d["checks"])
        if fixable:
            st.warning("Step 2 will refuse the PO until these are also fixed in the sheet:")
            show_fails(d["checks"])
        red, amber, rules, everything = st.tabs([
            f"Red: a guess, fix it ({n_red})", f"Amber: check it ({n_amber})",
            f"Amber: filled by a house rule ({int(rule_df['Rows'].sum()) if len(rule_df) else 0} cells)",
            "All checks"])
        with red:
            st.dataframe(red_df, hide_index=True, width="stretch", column_config=GROUP_COLS)
        with amber:
            st.dataframe(amber_df, hide_index=True, width="stretch", column_config=GROUP_COLS)
        with rules:
            st.caption("Values the brand config or a house convention sets, such as Vendor, Status and cost. "
                       "Glance down the list once rather than cell by cell.")
            st.dataframe(rule_df, hide_index=True, width="stretch", column_config=GROUP_COLS)
        with everything:
            checks_table(d["checks"])
    if d["po"] is None:
        checks_table(d["checks"])

# ---- step 2 --------------------------------------------------------------------
st.header("Step 2. Make the upload and delivery files")
st.write("Upload the PO you checked and saved. Every check has to pass. If any check fails you get no files "
         "at all, so a half-made set can never be imported.")
po_up = st.file_uploader("Checked PO (.xlsx)", type=["xlsx"], key="w_po")
need2 = [n for n, ok in (("a brand", cfg), ("the catalog export", S.get("catalog")), ("the checked PO", po_up))
         if not ok]
if need2:
    st.caption("To make the files, add " + and_join(need2) + ".")
if st.button("Make upload files", type="primary", disabled=bool(need2)):
    S.pop("final", None)
    with st.spinner("Checking the PO and making the files."):
        try:
            when = service.now()
            with tempfile.TemporaryDirectory(prefix="oc-page-") as tmp:
                po_path = save(tmp, safe_name(po_up.name), po_up.getvalue())
                zbytes, checks, errors = service.finalize(po_path, save(tmp, "catalog.csv", S["catalog"][1]), cfg,
                                                          when=when, vendors=vendorsm.streamlit_checker())
                prefix = service.run_prefix(po_path, cfg, when)
            S["final"] = dict(zip=zbytes, checks=checks, errors=errors, file=service.zip_name(prefix),
                              run=prefix.rstrip("-"),
                              made_from=f"{po_up.name} and {S['catalog'][0]}, brand config {cfg['_path']}",
                              po_xlsx=po_up.getvalue() if zbytes is None else None, explain=None, explain_note=None)
        except Exception as e:
            st.error("Something went wrong making the files. Send Colwyn the message below.")
            st.exception(e)

if S.get("final"):
    f = S["final"]
    st.caption(f"Checked {f['made_from']}.")
    show_vendor_warnings(f["checks"])
    if f["zip"] is None:
        st.error(f"No files were made: {len(service.fails(f['checks']))} check(s) failed. Fix these in the PO, "
                 "save it and upload it again.")
        show_fails(f["checks"])
        offer_explanation(f, "w_explain_final", EXPLAIN_FINAL_BUTTON, service.explain_finalize, "po.xlsx", "po_xlsx")
        show_explanation(f.get("explain"), f.get("explain_note"))
        if not f["errors"].empty:
            st.write("Rows the po-validator gate rejected. Row numbers are rows of PU-new, which holds only the PO's "
                     "NEW rows, so find them by SKU.")
            st.dataframe(f["errors"], hide_index=True, width="stretch")
    else:
        names = zipfile.ZipFile(io.BytesIO(f["zip"])).namelist()
        st.success("No check failed.")
        for c in f["checks"]:
            if c["Check"] == REFUSED_CHECK:
                st.warning(c["Detail"])
        st.download_button("Download the upload and delivery files (.zip)", f["zip"], file_name=f["file"],
                           mime="application/zip", type="primary", on_click="ignore")
        st.write("Inside: " + ", ".join(names) + ".")
        st.info("Nothing has been imported. Importing creates and changes products in the store, so check with "
                "Colwyn before you import. PU-new creates the new products. PU-merge changes three things on each "
                "re-bought product: its season, its season tag and the cost of every size (to this order's cost). "
                "PU-merge-new-sizes adds the ordered sizes a product lacks, at that cost. The order is PU-new, then "
                "PU-merge, then PU-merge-new-sizes. Keep PU-merge-ROLLBACK: it puts the season, the tag and the old "
                "costs back. "
                "PU-description holds the new products' descriptions (Variant SKU, Command UPDATE, Body HTML): "
                "import after the products are created, once PU-new is in. Its UPDATE rows fail rather than "
                "create a product if it goes in first; the Checks say which descriptions were held back and why. "
                "Use the PU-merge-ROLLBACK from the same zip as the PU-merge you import, made before importing. "
                f"Every file in this zip carries run id {f['run']}. If you "
                "change the PO and make the files again, import the new zip's PU-merge and keep the new zip's "
                "ROLLBACK, because an older ROLLBACK misses whatever the change added. Never use a ROLLBACK made "
                "after importing PU-merge: it is built from a catalog that already holds the new values, so it puts "
                "nothing back. Read the amber checks below first.")
    checks_table(f["checks"])
