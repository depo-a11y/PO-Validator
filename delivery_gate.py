"""Pre-PO delivery-records gate: a Shopify purchase order may only be created once the
three delivery records already reflect the shipment.

  1. Delivery update   master Google Sheet, tab = season. A row whose `Invoice No` holds the
                       invoice number, with `Delivery` = tranche, `Total Qty` = the PO's units
                       and, when given, ` INV Value ` = the invoice value.
  2. Delivery files    Drive <season root>/<season>/<brand folder>/Delivery/<tranche>/ exists
                       and holds the invoice and at least one supporting shipping document
                       (packing list, delivery note or waybill).
  3. Delivery sheet    the brand's `<Brand> <Season> Delivery` sheet in that Delivery folder
                       has a column headed with the tranche, and its quantity per Variant SKU
                       equals the PO CSV's quantity per SKU.

Every check that fails or cannot be read BLOCKS (Hype, 2026-12-11: "block, yes"). A record
that cannot be read is never treated as up to date.

CLI (exit 0 = pass, 1 = blocked):

  python delivery_gate.py --po-csv PO.csv --invoice 178094509 --brand Adidas \
      --season SS27 --tranche 1D [--invoice-value 13210]

Credentials come from the same config as vendor_check (env or .streamlit/secrets.toml):
gcp_service_account, DRIVE_SEASON_FOLDER_ID, plus DELIVERY_UPDATE_SHEET_ID (optional;
defaults to the live Delivery update sheet). The service account needs read access to the
season folders and to the Delivery update sheet.
"""
import argparse
import csv
import io
import os
import re
import sys
from dataclasses import dataclass, field

import vendor_check

DEFAULT_DELIVERY_UPDATE_SHEET_ID = "1DHyJ3qtzwPAvlGaSrHstWkntnBLAdkTVAsLAbPBpSI8"
HTTP_TIMEOUT = 20
FOLDER_MIME = "application/vnd.google-apps.folder"
SHEET_MIME = "application/vnd.google-apps.spreadsheet"

PASS, BLOCK = "pass", "block"

# Supporting shipping documents. A file counts as one when its name has one of these words,
# or a long reference number that is not the invoice number (adidas names its delivery note
# and DHL waybill by number only: "...-3646084086.pdf", "...-AU_5038237573.pdf").
SUPPORT_WORDS = ("packing", "packlist", "delivery note", "delivery_note", "deliverynote",
                 "waybill", "awb", "bill of lading", "bol", "dn", "pl", "shipping", "dhl",
                 "fedex", "ups", "tnt")
INVOICE_WORDS = ("invoice", "inv", "fattura", "facture", "rechnung")
# Files our own PO builds drop in the tranche folder: never evidence of a delivery.
GENERATED_RE = re.compile(r"shopify_purchase_order|receive_check|readme|\.md$|\.csv$", re.I)
LONG_NUMBER_RE = re.compile(r"\d{6,}")


@dataclass
class Check:
    name: str
    status: str
    problems: list = field(default_factory=list)
    details: list = field(default_factory=list)


@dataclass
class GateResult:
    checks: list

    @property
    def passed(self):
        return all(c.status == PASS for c in self.checks)

    def report(self):
        lines = ["PASS: delivery records are up to date, the PO can be created."
                 if self.passed else
                 "BLOCKED: do not create this PO until the delivery records below are updated."]
        for c in self.checks:
            lines.append(f"\n[{'OK' if c.status == PASS else 'BLOCK'}] {c.name}")
            lines += [f"  - {p}" for p in c.problems]
            lines += [f"    {d}" for d in c.details]
        return "\n".join(lines)


# ---------------------------------------------------------------- parsing helpers

def norm(value):
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def norm_invoice(value):
    """Invoice numbers compare as marais-delivery-tracker's PO receipt step does: case and
    punctuation folded, and leading zeros of each digit run folded, so `2026/31/0017210` and
    `2026/31/17210` (Margiela vs JAS) and `0046171` and `46171` are one number."""
    s = re.sub(r"\d+", lambda m: m.group().lstrip("0") or "0", str(value or "").lower())
    return re.sub(r"[^a-z0-9]", "", s)


def split_invoices(value):
    """'A, B' -> ['A', 'B']: a PO's Reference number may list several invoices."""
    return [t.strip() for t in re.split(r"[,;]", str(value or "")) if t.strip()]


def invoice_tokens(cell):
    return {norm_invoice(t) for t in re.split(r"[,;&+\n]|\s{2,}|\band\b", str(cell or "")) if t.strip()}


def to_number(value):
    """'10,073.40', ' $ 34.00 ', '164', '109.00' -> float. Blank or text -> None."""
    s = re.sub(r"[^\d.\-]", "", str(value or ""))
    if s in ("", "-", ".", "-."):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def header_index(header, *names):
    wanted = {norm(n) for n in names}
    for i, h in enumerate(header):
        if norm(h) in wanted:
            return i
    return None


def cell(row, i):
    return row[i] if i is not None and i < len(row) else ""


def read_po_csv(text):
    """{SKU: qty} from a Shopify PO import CSV (SKU, Barcode, Supplier SKU, Quantity, Cost, Tax)."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    fields = {norm(f): f for f in (reader.fieldnames or [])}
    if "sku" not in fields or "quantity" not in fields:
        raise ValueError("PO CSV needs SKU and Quantity columns")
    out = {}
    for row in reader:
        sku = str(row[fields["sku"]] or "").strip()
        if not sku:
            continue
        qty = to_number(row[fields["quantity"]])
        if qty is None:
            raise ValueError(f"PO CSV: SKU {sku} has no numeric Quantity")
        out[sku] = out.get(sku, 0) + qty
    if not out:
        raise ValueError("PO CSV has no lines")
    return out


def fmt(n):
    return f"{n:,.2f}".rstrip("0").rstrip(".") if n is not None else "blank"


# ---------------------------------------------------------------- the three checks (pure)

def check_delivery_update(rows, invoices, tranche, expected_qty, brand=None, invoice_value=None):
    """rows: the season tab as a list of lists. invoices: one invoice number or a list (a PO may
    cover several invoices, each with its own row). The rows' Total Qty must add up to the PO's
    units and, when given, their INV Value to invoice_value."""
    name = "Delivery update"
    invoices = split_invoices(invoices) if isinstance(invoices, str) else list(invoices)
    # The header is on row 1 on SS26+ and row 2 on older tabs; never assume row 1.
    hdr_at = next((i for i, r in enumerate(rows[:7]) if header_index(r, "Invoice No") is not None), None)
    if hdr_at is None:
        return Check(name, BLOCK, ["Could not find an 'Invoice No' column on the season tab."])
    header = rows[hdr_at]
    wanted = {"delivery": ("Delivery",), "brand": ("BRANDS", "Brand"), "invoice": ("Invoice No",),
              "pf": ("PF No",), "qty": ("Total Qty",), "value": ("INV Value",)}
    # A duplicated header is an error, never last-wins (the tab has 'Status' twice).
    dupes = [n for n in sum(wanted.values(), ()) if sum(norm(h) == norm(n) for h in header) > 1]
    if dupes:
        return Check(name, BLOCK, [f"The season tab has more than one '{dupes[0]}' column."])
    col = {k: header_index(header, *v) for k, v in wanted.items()}
    problems, details, total_qty, total_val, missing = [], [], 0.0, 0.0, False
    for invoice in invoices:
        want = norm_invoice(invoice)
        hits = [(i + hdr_at + 2, r) for i, r in enumerate(rows[hdr_at + 1:])
                if want in invoice_tokens(cell(r, col["invoice"])) | invoice_tokens(cell(r, col["pf"]))]
        if not hits:
            problems.append(f"No row has invoice {invoice}. Add the shipment's row to the season tab "
                            "before creating the PO.")
            missing = True
            continue
        if len(hits) > 1:
            problems.append(f"Invoice {invoice} is on {len(hits)} rows "
                            f"({', '.join(str(n) for n, _ in hits)}); keep one.")
            missing = True
            continue
        rownum, row = hits[0]
        delivery = str(cell(row, col["delivery"])).strip()
        details.append(f"Row {rownum}: {cell(row, col['brand']).strip()} {delivery}, "
                       f"invoice {cell(row, col['invoice']).strip()}, qty {cell(row, col['qty']).strip()}")
        # 'FW26 1D' is how some brands label a tranche; the tranche is its last word.
        if not delivery or norm(delivery.split()[-1]) != norm(tranche):
            problems.append(f"Row {rownum} Delivery is '{delivery or 'blank'}', expected '{tranche}'.")
        qty = to_number(cell(row, col["qty"]))
        if qty is None:
            problems.append(f"Row {rownum} Total Qty is blank.")
        total_qty += qty or 0
        val = to_number(cell(row, col["value"]))
        if invoice_value is not None and val is None:
            problems.append(f"Row {rownum} INV Value is blank.")
        total_val += val or 0
        label = norm(cell(row, col["brand"]))
        if brand and norm(brand) not in label and label not in norm(brand):
            details.append(f"Note: BRANDS is '{cell(row, col['brand']).strip()}', not '{brand}' "
                           "(labels vary by season, so this does not block).")
    if not missing:
        if abs(total_qty - expected_qty) > 1e-6:
            problems.append(f"Total Qty is {fmt(total_qty)}, the PO has {fmt(expected_qty)} units.")
        if invoice_value is not None and abs(total_val - invoice_value) > 0.005:
            problems.append(f"INV Value is {fmt(total_val)}, the invoice is {fmt(invoice_value)}.")
    return Check(name, BLOCK if problems else PASS, problems, details)


def classify_files(names, invoices):
    """(invoice_files, support_files) among the tranche folder's file names."""
    wants = {norm_invoice(i) for i in (split_invoices(invoices) if isinstance(invoices, str) else invoices)}
    invoices, support = [], []
    for n in names:
        if GENERATED_RE.search(n):
            continue
        low = n.lower()
        words = set(re.split(r"[^a-z]+", low))
        has_inv = any(w and w in norm_invoice(n) for w in wants)
        if (has_inv or any(w in words or w in low for w in INVOICE_WORDS if len(w) > 3)
                or "inv" in words) and not any(w in low for w in ("packing", "proforma")):
            invoices.append(n)
        elif any((w in words) if len(w) <= 3 else (w in low) for w in SUPPORT_WORDS) or \
                any(norm_invoice(m) not in wants for m in LONG_NUMBER_RE.findall(n)):
            support.append(n)
    return invoices, support


def check_delivery_files(folder_found, names, invoice, path):
    name = "Delivery files"
    if not folder_found:
        return Check(name, BLOCK, [f"Folder {path} does not exist. Create it and file the invoice "
                                   "and packing list / delivery note / waybill in it."])
    invoices, support = classify_files(names, invoice)
    problems = []
    if not invoices:
        problems.append(f"No invoice in {path} (a file named with the invoice number or 'invoice').")
    if not support:
        problems.append(f"No packing list, delivery note or waybill in {path}.")
    details = [f"Invoice: {', '.join(invoices) or 'none'}", f"Shipping docs: {', '.join(support) or 'none'}"]
    return Check(name, BLOCK if problems else PASS, problems, details)


def tranche_column(header, tranche, invoices=()):
    """The tranche's quantity column. Brands like Margiela keep an invoice column beside the
    delivered one (`1D` and `1D - MM 19961`); the draft-PO run writes the invoice column at
    order time, so a `<tranche> ...` header naming one of the PO's invoices wins over `<tranche>`."""
    wants = {norm_invoice(i) for i in invoices if norm_invoice(i)}
    t = norm(tranche)
    for i, h in enumerate(header):
        nh = norm(h)
        if nh.startswith(t + " ") and any(w in norm_invoice(m) or norm_invoice(m) in w
                                          for m in re.findall(r"\d{4,}", nh) for w in wants):
            return i
    return header_index(header, tranche)


def check_delivery_sheet(sheet_title, rows, tranche, po_qty, invoices=()):
    """rows: the brand delivery sheet's first tab. po_qty: {SKU: qty} from the PO CSV."""
    name = "Delivery sheet"
    if rows is None:
        return Check(name, BLOCK, ["No '<Brand> <Season> Delivery' sheet in the Delivery folder."])
    header = rows[0] if rows else []
    invoices = split_invoices(invoices) if isinstance(invoices, str) else list(invoices)
    t_col, sku_col = tranche_column(header, tranche, invoices), header_index(header, "Variant SKU", "SKU")
    if sku_col is None:
        return Check(name, BLOCK, [f"'{sheet_title}' has no 'Variant SKU' column."])
    if t_col is None:
        return Check(name, BLOCK, [f"'{sheet_title}' has no '{tranche}' column. Add it and fill in "
                                   "the delivered quantity per SKU."])
    tranche = str(header[t_col]).strip()
    sheet_qty = {}
    for r in rows[1:]:
        sku, q = str(cell(r, sku_col)).strip(), to_number(cell(r, t_col))
        if sku and q:
            sheet_qty[sku] = sheet_qty.get(sku, 0) + q
    problems = []
    diffs = [f"{s}: sheet {fmt(sheet_qty.get(s))}, PO {fmt(po_qty.get(s))}"
             for s in sorted(set(sheet_qty) | set(po_qty)) if sheet_qty.get(s, 0) != po_qty.get(s, 0)]
    if not sheet_qty:
        problems.append(f"'{sheet_title}' column '{tranche}' is empty.")
    elif diffs:
        problems.append(f"'{sheet_title}' column '{tranche}' differs from the PO on {len(diffs)} SKU(s):")
    total_s, total_p = sum(sheet_qty.values()), sum(po_qty.values())
    details = (diffs[:25] + ([f"... and {len(diffs) - 25} more"] if len(diffs) > 25 else [])) if sheet_qty else []
    details.append(f"Sheet '{tranche}' total {fmt(total_s)} units on {len(sheet_qty)} SKUs; "
                   f"PO {fmt(total_p)} units on {len(po_qty)} SKUs.")
    return Check(name, BLOCK if problems else PASS, problems, details)


# ---------------------------------------------------------------- Google reads

class Google:
    """Read-only Drive + Sheets through the service account."""

    def __init__(self, sa_info, session=None):
        if session is None:
            from google.oauth2 import service_account
            from google.auth.transport.requests import AuthorizedSession
            creds = service_account.Credentials.from_service_account_info(dict(sa_info), scopes=[
                "https://www.googleapis.com/auth/drive.readonly",
                "https://www.googleapis.com/auth/spreadsheets.readonly"])
            session = AuthorizedSession(creds)
        self.s = session

    def children(self, parent, mime=None):
        q = f"'{parent}' in parents and trashed=false" + (f" and mimeType='{mime}'" if mime else "")
        out, token = [], None
        while True:
            params = {"q": q, "fields": "nextPageToken,files(id,name,mimeType)", "pageSize": 1000,
                      "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
            if token:
                params["pageToken"] = token
            r = self.s.get("https://www.googleapis.com/drive/v3/files", params=params, timeout=HTTP_TIMEOUT)
            r.raise_for_status()
            body = r.json()
            out += body.get("files", [])
            token = body.get("nextPageToken")
            if not token:
                return out

    def sheet_tabs(self, sheet_id):
        r = self.s.get(f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}",
                       params={"fields": "sheets.properties.title"}, timeout=HTTP_TIMEOUT)
        r.raise_for_status()
        return [t["properties"]["title"] for t in r.json().get("sheets", [])]

    def values(self, sheet_id, tab):
        r = self.s.get(f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/"
                       f"'{tab.replace(chr(39), chr(39) * 2)}'", timeout=HTTP_TIMEOUT,
                       params={"valueRenderOption": "FORMATTED_VALUE"})
        r.raise_for_status()
        return r.json().get("values", [])


def pick_brand_folder(folders, brand):
    """The brand folder under a season folder: names are hand-typed ('Adidas (PO)', 'AMIRI')."""
    b = norm(brand)
    strip = lambda n: norm(re.sub(r"\(.*?\)", "", n))
    exact = [f for f in folders if strip(f["name"]) == b]
    if len(exact) == 1:
        return exact[0], []
    loose = [f for f in folders if strip(f["name"]).startswith(b) or b.startswith(strip(f["name"]) or "\0")]
    if len(loose) == 1:
        return loose[0], []
    return None, [f["name"] for f in (exact or loose)]


def run_gate(g, cfg, po_qty, invoice, brand, season, tranche, invoice_value=None):
    expected = sum(po_qty.values())
    checks = []

    # 1. Delivery update
    sheet_id = cfg.get("DELIVERY_UPDATE_SHEET_ID") or DEFAULT_DELIVERY_UPDATE_SHEET_ID
    try:
        tabs = g.sheet_tabs(sheet_id)
        tab = next((t for t in tabs if norm(t) == norm(season)), None)
        if tab is None:
            checks.append(Check("Delivery update", BLOCK, [f"No '{season}' tab on the Delivery update sheet."]))
        else:
            checks.append(check_delivery_update(g.values(sheet_id, tab), invoice, tranche, expected,
                                                brand, invoice_value))
    except Exception as e:
        checks.append(Check("Delivery update", BLOCK, [f"Could not read the Delivery update sheet: {e}"]))

    # 2 + 3. Locate <root>/<season>/<brand>/Delivery
    path = f"{season}/{brand}/Delivery/{tranche}"
    try:
        root = cfg.get("DRIVE_SEASON_FOLDER_ID")
        if not root:
            raise LookupError("DRIVE_SEASON_FOLDER_ID not set")
        season_f = next((f for f in g.children(root, FOLDER_MIME) if norm(f["name"]) == norm(season)), None)
        if season_f is None:
            raise LookupError(f"no '{season}' season folder")
        brand_f, many = pick_brand_folder(g.children(season_f["id"], FOLDER_MIME), brand)
        if brand_f is None:
            raise LookupError(f"brand folder for '{brand}' under {season} "
                              + (f"is ambiguous: {', '.join(many)}" if many else "not found"))
        path = f"{season}/{brand_f['name']}/Delivery/{tranche}"
        delivery_f = next((f for f in g.children(brand_f["id"], FOLDER_MIME) if norm(f["name"]) == "delivery"), None)
        if delivery_f is None:
            checks.append(check_delivery_files(False, [], invoice, f"{season}/{brand_f['name']}/Delivery"))
            checks.append(check_delivery_sheet(None, None, tranche, po_qty))
            return GateResult(checks)
        items = g.children(delivery_f["id"])
        tranche_f = next((f for f in items if f["mimeType"] == FOLDER_MIME and norm(f["name"]) == norm(tranche)), None)
        names = [f["name"] for f in g.children(tranche_f["id"]) if f["mimeType"] != FOLDER_MIME] if tranche_f else []
        checks.append(check_delivery_files(tranche_f is not None, names, invoice, path))

        sheets = [f for f in items if f["mimeType"] == SHEET_MIME and norm(season) in norm(f["name"])
                  and "delivery" in norm(f["name"])]
        if len(sheets) > 1:
            checks.append(Check("Delivery sheet", BLOCK, ["More than one delivery sheet in the Delivery folder: "
                                                          + ", ".join(f["name"] for f in sheets)]))
        elif not sheets:
            checks.append(check_delivery_sheet(None, None, tranche, po_qty))
        else:
            sh = sheets[0]
            first_tab = g.sheet_tabs(sh["id"])[0]
            checks.append(check_delivery_sheet(sh["name"], g.values(sh["id"], first_tab), tranche, po_qty,
                                                split_invoices(invoice)))
    except Exception as e:
        done = {c.name for c in checks}
        for n in ("Delivery files", "Delivery sheet"):
            if n not in done:
                checks.append(Check(n, BLOCK, [f"Could not read {path} on Drive: {e}"]))
    return GateResult(checks)


def load_config():
    return config_from(vendor_check.secrets_file(), os.environ)


def config_from(*mappings):
    """vendor_check's config plus DELIVERY_UPDATE_SHEET_ID. Later mappings win."""
    cfg = vendor_check.config_from(*mappings)
    for m in mappings:
        try:
            v = m.get("DELIVERY_UPDATE_SHEET_ID") if hasattr(m, "get") else None
        except Exception:
            v = None
        if v:
            cfg["DELIVERY_UPDATE_SHEET_ID"] = v
    return cfg


def main(argv=None, cfg=None, google=None):
    ap = argparse.ArgumentParser(description="Block a Shopify PO until the delivery records are updated.")
    ap.add_argument("--po-csv", required=True, help="the shopify_purchase_order.csv to be imported")
    ap.add_argument("--invoice", required=True, help="supplier invoice number(s), comma-separated, as in the PO's Reference number")
    ap.add_argument("--brand", required=True)
    ap.add_argument("--season", required=True, help="e.g. SS27")
    ap.add_argument("--tranche", required=True, help="e.g. 1D")
    ap.add_argument("--invoice-value", type=float, help="invoice total (all invoices), to check INV Value")
    a = ap.parse_args(argv)
    try:
        with open(a.po_csv, encoding="utf-8-sig") as f:
            po_qty = read_po_csv(f.read())
    except (OSError, ValueError) as e:
        print(f"BLOCKED: cannot read the PO CSV: {e}")
        return 1
    cfg = load_config() if cfg is None else cfg
    if google is None:
        if cfg.get("gcp_service_account_error") or not cfg.get("gcp_service_account"):
            print("BLOCKED: Google service account not configured, so the delivery records cannot be checked.")
            return 1
        google = Google(cfg["gcp_service_account"])
    result = run_gate(google, cfg, po_qty, a.invoice, a.brand, a.season, a.tranche, a.invoice_value)
    print(result.report())
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
