"""Streamlit page: run the pre-PO delivery-records gate on a PO CSV before importing it."""
import os
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import delivery_gate as dg  # noqa: E402

st.set_page_config(page_title="Delivery records check", layout="wide")
st.title("🚚 Delivery records check (before creating a PO)")
st.caption("A PO may only be created once the Delivery update row, the delivery files folder and "
           "the brand delivery sheet all reflect this shipment. Any failed or unreadable check blocks.")

po_file = st.file_uploader("Shopify PO CSV (shopify_purchase_order.csv)", type=["csv"])
c1, c2, c3, c4, c5 = st.columns(5)
invoice = c1.text_input("Invoice number")
brand = c2.text_input("Brand", help="As the brand folder is named, e.g. Adidas")
season = c3.text_input("Season", value="SS27")
tranche = c4.text_input("Tranche", value="1D")
value = c5.text_input("Invoice value (optional)")

if st.button("Check delivery records", type="primary", disabled=not (po_file and invoice and brand and season and tranche)):
    try:
        po_qty = dg.read_po_csv(po_file.getvalue().decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as e:
        st.error(f"BLOCKED: cannot read the PO CSV: {e}")
        st.stop()
    cfg = dg.config_from(os.environ, st.secrets)
    if cfg.get("gcp_service_account_error") or not cfg.get("gcp_service_account"):
        st.error("BLOCKED: Google service account not configured, so the delivery records cannot be checked.")
        st.stop()
    inv_value = dg.to_number(value) if value.strip() else None
    with st.spinner("Reading the Delivery update, Drive folder and brand sheet..."):
        result = dg.run_gate(dg.Google(cfg["gcp_service_account"]), cfg, po_qty,
                             invoice.strip(), brand.strip(), season.strip(), tranche.strip(), inv_value)
    if result.passed:
        st.success("PASS: delivery records are up to date. The PO can be created.")
    else:
        st.error("BLOCKED: do not create this PO until the delivery records below are updated.")
    for c in result.checks:
        with st.expander(f"{'✅' if c.status == dg.PASS else '⛔'} {c.name}", expanded=c.status != dg.PASS):
            for p in c.problems:
                st.markdown(f"- {p}")
            if c.details:
                st.code("\n".join(c.details), language=None)
