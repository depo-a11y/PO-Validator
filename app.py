import streamlit as st
import pandas as pd
import os
import re
import io

from typo_check import validate_typos
import vendor_check

st.set_page_config(page_title="Excel Validator", layout="wide")
st.title("📦 Excel Product Validator")

uploaded_file = st.file_uploader("Drag and drop your Excel file here", type=["xlsx"])

# ---------------- HELPERS ----------------

def get_excel_row(index):
    return index + 2


# (keep your existing functions EXACTLY as-is below this point)
# I trimmed repetitive ones for readability in chat,
# but in your real file you paste them unchanged:

# 👉 COPY ALL YOUR FUNCTIONS HERE:
# validate_vendors
# validate_size_scale
# validate_duplicate_skus
# validate_tags_and_type
# check_mandatory_empty_cells
# validate_data_and_log_errors
# validate_cost_currency_format
# run_transformations
# assign_size_scale

# ----------------------------------------
def get_excel_row(index):
    """Converts pandas index to Excel row number (1-based, plus 1 for header)."""
    return index + 2

# Check Vendor is known (Shopify, Drive PO folders, seed list): see vendor_check.py
class _Degraded(Exception):
    pass


def _vendor_config():
    return vendor_check.config_from(os.environ, st.secrets)


@st.cache_data(ttl=10 * 60, show_spinner=False)
def _known_vendors_recent():
    return vendor_check.load_known(_vendor_config())


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def _known_vendors_complete():
    known = _known_vendors_recent()
    if known.degraded:
        raise _Degraded
    return known


def known_vendors():
    """A fully live list is kept 24h; a fallback is kept 10 minutes, then fetched again."""
    try:
        return _known_vendors_complete()
    except _Degraded:
        return _known_vendors_recent()


def web_lookup(vendor):
    """Found / not found is kept 24h per vendor, process-wide. A failed check is kept for its
    cache_seconds: an hour if it was billed, 10 minutes after a timeout, otherwise not at all."""
    hit = vendor_check.WEB_CACHE.get(vendor)
    if hit:
        return hit
    r = vendor_check.web_lookup(vendor, _vendor_config())
    vendor_check.WEB_CACHE.put(vendor, r)
    return r


def validate_vendors(df):
    """Blocks a misspelt vendor or one not found online, warns on a new one found online,
    passes a known one (Case-Sensitive)."""
    print("🏢 Validating Vendor names (Case-Sensitive)...")
    known = known_vendors()
    results = vendor_check.check_vendors(
        df, known, web_lookup, lambda k: vendor_check.refresh_drive(k, _vendor_config()),
        vendor_check.WEB_CACHE.get)
    for r, rows in results:
        if r.status == "new":
            print(f"🆕 NEW VENDOR - Rows {rows[:10]}: '{r.vendor}'")
            st.warning(vendor_check.markdown_escape(f"🆕 {r.message} (rows {', '.join(map(str, rows[:10]))})"))
    if known.degraded:
        note = "; ".join(f"{k}: {v}" for k, v in known.provenance.items() if v != "live")
        print(f"⚠️ Vendor list incomplete - {note}")
        st.warning(vendor_check.markdown_escape(
            f"⚠️ Vendor list is incomplete, so a correct new brand may show as new or "
            f"a misspelling may be missed. {note}"))
    for reason in dict.fromkeys(r.web_error for r, _ in results if r.web_error):
        print(f"⚠️ Online brand check unavailable - {reason}")
        st.warning(vendor_check.markdown_escape(
            f"⚠️ Online brand check unavailable ({reason}), so a vendor that is not in "
            "Shopify or the Drive PO folders is blocked."))
    blocks = [(r, rows) for r, rows in results if r.status == "block"]
    for r, rows in blocks:
        print(f"❌ INVALID VENDOR - Rows {rows[:10]}: '{r.vendor}'")
        st.error(vendor_check.markdown_escape(f"❌ {r.message} (rows {', '.join(map(str, rows[:10]))})"))
    if blocks:
        st.error("\n🛑 Vendor casing or naming error. Please fix before proceeding.")
        st.stop()
    print("✅ Vendor validation passed.")
# Check Size scale
def validate_size_scale(df):
    """Validates Size Scale against the approved 7 values (Case-Sensitive)."""
    approved_scales = [
    "CLOTHING WOMEN’S IT/FR",
    "ONE_SIZE",
    "CLOTHING MEN'S STANDARD NUMERIC",
    "CLOTHING MEN'S STANDARD",
    "CLOTHING MEN'S IT/FR",
    "WOMEN'S JEANS",
    "WOMEN SHOES EUROPE",
    "MEN SHOES EUROPE",
    "CLOTHING WOMEN’S STANDARD",
    "MEN'S JEANS",
    "CLOTHING WOMEN'S STANDARD NUMERIC",
    "BELTS WOMEN'S CM",
    "BELTS MEN'S CM",
    "SHOES US MEN",
    "WOMEN SHOES US",
    "SHOES MEN’S JAPAN"
]
    col_name = "Metafield: custom.size_scale [single_line_text_field]"
    
    print("📏 Validating Size Scales...")
    error_found = False
    for idx, row in df.iterrows():
        actual_scale = str(row.get(col_name, "")).strip()
        if actual_scale not in approved_scales:
            #print(f"❌ INVALID SIZE SCALE - Row {get_excel_row(idx)}: '{actual_scale}' (Must be: {approved_scales})")
            error_found = True
            
    if error_found:
        st.error(f"❌ INVALID SIZE SCALE - Row {get_excel_row(idx)}: '{actual_scale}' (Must be: {approved_scales})")
        st.stop()   
    print("✅ Size Scale validation passed.")
# Check duplicate SKU's
def validate_duplicate_skus(df):
    """Exits if duplicate Variant SKUs are found."""
    sku_col = "Variant SKU"
    if sku_col in df.columns:
        duplicates = df[df.duplicated(subset=[sku_col], keep=False)]
        if not duplicates.empty:
            print("\n👯 DUPLICATE SKUS FOUND:")
            unique_dupes = duplicates[sku_col].unique()
            for sku in unique_dupes:
                rows = [get_excel_row(i) for i in duplicates.index[duplicates[sku_col] == sku]]
                print(f"❌ SKU: '{sku}' appears on Rows: {rows}")
            st.error("\n🛑 Duplicate SKUs detected. Process stopped.")
            st.stop()  
    print("✅ SKU uniqueness check passed.")
# Check Tags and Type against expected
def validate_tags_and_type(df, template_file="expected_tags.xlsx"):
    """Strictly validates Product Type and Tags against a template file."""
    if not os.path.exists(template_file):
        print(f"⚠️ Warning: '{template_file}' not found. Skipping tag validation.")
        return

    print("🏷️  Validating Product Types and Tags...")
    try:
        template_df = pd.read_excel(template_file)
        template_df.columns = [str(c).strip() for c in template_df.columns]
        type_col = 'Type' if 'Type' in template_df.columns else 'Product Type'
        tags_col = 'Tags'
        
        if type_col not in template_df.columns or tags_col not in template_df.columns:
            st.error(f"🛑 Error: {template_file} must have columns named 'Type' and 'Tags'.")
            st.stop()  

        tag_lookup = {str(r[type_col]).strip(): {t.strip() for t in str(r[tags_col]).split(',') if t.strip()} for _, r in template_df.iterrows()}

        for idx, row in df.iterrows():
            actual_type = str(row.get("Type", "")).strip()
            actual_tags = {t.strip() for t in str(row.get("Tags", "")).split(',') if t.strip()}
            
            if actual_type not in tag_lookup:
                print(f"❌ INVALID PRODUCT TYPE - Row {get_excel_row(idx)}: '{actual_type}'")
                st.error(f"❌ INVALID PRODUCT TYPE - Row {get_excel_row(idx)}: '{actual_type}'")
                st.stop()  
            
            required_tags = tag_lookup[actual_type]
            if not required_tags.issubset(actual_tags):
                print(f"❌ MISSING TAGS - Row {get_excel_row(idx)} | Type: '{actual_type}' | Missing: {list(required_tags - actual_tags)}")
                st.error(f"❌ MISSING TAGS - Row {get_excel_row(idx)} | Type: '{actual_type}' | Missing: {list(required_tags - actual_tags)}")
                st.stop()  
        print("✅ Tag/Type validation passed.")
    except Exception as e:
        st.error(f"❌ Fatal error reading {template_file}: {e}")
        st.stop() 
# Check product copy for misspellings (advisory: never stops the import)
def report_typos(df):
    """Surfaces likely typos in Title, Body HTML, colourway and SEO title.

    Deliberately does not call st.stop(). A wrongly flagged colour name must
    not block a PO import, so this warns and lets the buyer decide.
    """
    print("📝 Checking product copy for typos...")
    try:
        rows = validate_typos(df)
    except FileNotFoundError as e:
        st.warning(f"⚠️ Typo check skipped: {e}")
        print(f"WARNING: typo check skipped: {e}")
        return []

    if not rows:
        print("✅ No typos detected.")
        st.success("✅ No typos detected in product copy.")
        return []

    for r in rows:
        print(f"📝 POSSIBLE TYPO - Row {r['Row']} | {r['Column']}: {r['Details']}")
    st.warning(
        f"📝 {len(rows)} possible typo(s) in product copy. "
        "Review these before importing, then either fix the sheet or add the "
        "word to typo_allowlist.txt."
    )
    st.dataframe(pd.DataFrame(rows)[["Row", "Column", "Word", "Suggestion", "SKU"]],
                 use_container_width=True)
    return rows

# Check critical cells are not empty
def check_mandatory_empty_cells(df, columns_to_check):
    optional_cols = [
        "Metafield: custom.made_in [single_line_text_field]",
        "Variant Metafield: Variant.gtin [single_line_text_field]",
        "Variant HS Code",
        "Inventory Available: Defective",
        "Inventory Available: Marais Men - Chadstone", "Inventory Available: Marais Men - QV",
        "Inventory Available: Marais Women - Bourke", "Inventory Available: Marais Women - QV", 
        "Inventory Available: Photoshoot", "Inventory Available: Warehouse", 
        "Variant Inventory Tracker", "Variant Metafield: Variant.cost_price [single_line_text_field]"
    ]
    
    st.write("🔍 Scanning for empty cells...")

    errors = []

    for col in columns_to_check:
        if col in optional_cols:
            continue

        missing_mask = df[col].astype(str).str.strip().eq("") | df[col].isna()

        if missing_mask.any():
            for idx in df.index[missing_mask]:
                errors.append({
                    "Row": get_excel_row(idx),
                    "Column": col
                })

    # 🔥 Show ALL errors
    if errors:
        st.error(f"🛑 Found {len(errors)} empty mandatory cells")

        error_df = pd.DataFrame(errors)
        st.dataframe(error_df)

        st.stop()

    else:
        st.success("✅ No empty mandatory cells found")
# Check Margin + Title Tag length
def validate_data_and_log_errors(df):
    """Flags margin errors and title tag length issues."""
    errors = []
    print("💰 Checking Price Margins and SEO Title lengths...")
    for idx, row in df.iterrows():
        try:
            price = float(str(row.get("Variant Price", 0)).replace(',', '').replace('$', ''))
            cost = float(str(row.get("Variant Cost", 0)).replace(',', '').replace('$', ''))
            vendor_lower = str(row.get("Vendor", "")).strip().lower()
            if cost > 0:
                if vendor_lower in ["veja", "taion","trudon","creed","dior","represent"]:
                    threshold = 2.19
                elif vendor_lower == "maison margiela":
                    threshold = 2.25
                else:
                    threshold = 2.5
                if (price / cost) < threshold:
                    errors.append({"Row": get_excel_row(idx), "SKU": row.get("Variant SKU"), "Type": "LOW MARGIN", "Details": f"{round(price/cost, 2)}x"})
        except: pass

        title_tag = str(row.get("Metafield: title_tag", ""))
        if len(title_tag) > 60:
            errors.append({"Row": get_excel_row(idx), "SKU": row.get("Variant SKU"), "Type": "SEO TITLE TOO LONG", "Details": f"{len(title_tag)} chars"})

    if errors:
        pd.DataFrame(errors).to_excel("VALIDATION_ERRORS_REPORT.xlsx", index=False)
    return errors
# Check Cost Curreny Format
def validate_cost_currency_format(df):

    """Ensures Variant Cost Metafield is in format 'CURRENCY [space] VALUE' (e.g., EUR 150)."""
    col_name = "Variant Metafield: Variant.cost_price [single_line_text_field]"
    if col_name not in df.columns:
        return

    print("💶 Validating Cost Currency format...")
    error_found = False
    # Pattern: 3 uppercase letters, a space, then numbers (allowing decimals)
    pattern = r'^[A-Z]{3}\s\d+(\.\d{1,2})?$'
    
    for idx, row in df.iterrows():
        val = str(row.get(col_name, "")).strip()
        if val == "nan" or val == "": continue # Skip if empty/optional
        
        if not re.match(pattern, val):
            print(f"❌ INVALID COST FORMAT - Row {get_excel_row(idx)}: '{val}' (Expected format: 'EUR 123' or 'USD 123.45')")
            error_found = True
            
    if error_found:
        st.error("\n🛑 Cost currency format error. Please fix before proceeding.")
        st.stop() 
    print("✅ Cost currency format passed.")
# Assign Size Scale
def assign_size_scale(row):
    """
    Automatically assigns size scales based on Gender, Category, 
    and the numerical range of the Size (Option2 Value).
    """
    # 1. Extract and Clean Variables
    size_raw = str(row.get("Option2 Value", "")).strip().upper()
    gender = str(row.get("Metafield: custom.gender [single_line_text_field]", "")).strip().upper()
    category = str(row.get("Metafield: custom.category [single_line_text_field]", "")).strip().upper()
    sub_cat = str(row.get("Metafield: custom.sub_category [single_line_text_field]", "")).strip().upper()

    # Extract the first number found in the size string (e.g., '42.5' from 'EU 42.5')
    try:
        numbers = re.findall(r"\d+\.?\d*", size_raw)
        size_num = float(numbers[0]) if numbers else None
    except:
        size_num = None

    # Detect alpha sizes
    alpha_sizes = ["XXS", "XS", "S", "M", "L", "XL", "XXL", "XXXL", "3XL", "4XL"]
    is_alpha = any(a in size_raw for a in alpha_sizes)

    # 2. OVERRIDE: Global One Size check (If the literal size is OS)
    if size_raw in ["OS", "ONE SIZE", "U", "UNI", "NS"]:
        return "ONE_SIZE"

    # 3. BELT LOGIC
    if "BELT" in sub_cat or "BELT" in category:
        # We already checked for 'OS' above, so we assume these are sized belts
        return "BELTS MEN'S CM" if gender == "MEN" else "BELTS WOMEN'S CM"

    # 4. MEN'S SHOE LOGIC (Range Based)
    if gender == "MEN" and ("SHOE" in category or "FOOTWEAR" in category or "SHOE" in sub_cat):
        if size_num is not None:
            # US Scale (3 - 14)
            if 3 <= size_num <= 14:
                return "SHOES US MEN"
            
            # JAPAN Scale (24 - 29)
            if 24 <= size_num <= 29:
                return "SHOES MEN’S JAPAN"
            
            # EU Scale (35 - 47)
            if 35 <= size_num <= 47:
                return "MEN SHOES EUROPE"
        
        # Fallback for Men's Shoes if no number is found
        return "MEN SHOES EUROPE"

    # 5. WOMEN'S SHOE LOGIC
    if gender == "WOMEN" and ("SHOE" in category or "FOOTWEAR" in category or "SHOE" in sub_cat):
        if size_num is not None:

            if 34 <= size_num <= 42:
                return "WOMEN SHOES EUROPE"

            if 4 <= size_num <= 12:
                return "WOMEN SHOES US"

        return "WOMEN SHOES EUROPE"

    # 6. JEANS LOGIC
    if "JEANS" in sub_cat or "DENIM" in sub_cat:
        return "MEN'S JEANS" if gender == "MEN" else "WOMEN'S JEANS"

    # 7. CLOTHING LOGIC (Fallback to IT/FR for now)
    clothing_keywords = ["CLOTHING", "KNITWEAR", "OUTERWEAR", "READY TO WEAR"]
    if any(k in category for k in clothing_keywords) or any(k in sub_cat for k in clothing_keywords):

        # Alpha sizes always win
        if is_alpha:
            return "CLOTHING MEN'S STANDARD" if gender == "MEN" else "CLOTHING WOMEN’S STANDARD"

        if size_num is not None:

            # WOMEN EU clothing
            if gender == "WOMEN" and 32 <= size_num <= 50:
                return "CLOTHING WOMEN’S IT/FR"

            # MEN EU clothing
            if gender == "MEN" and 44 <= size_num <= 60:
                return "CLOTHING MEN'S IT/FR"

            # Waist sizes (jeans-style numbers like 28–40)
            if 26 <= size_num <= 40:
                return "MEN'S JEANS" if gender == "MEN" else "WOMEN'S JEANS"

        return "CLOTHING MEN'S STANDARD" if gender == "MEN" else "CLOTHING WOMEN’S STANDARD"

    # 8. FINAL FALLBACK
    return "ONE_SIZE"

def split_t(val):
    p = str(val).split()
    return pd.Series([p[0], p[1], " ".join(p[2:])]) if len(p) >= 3 else pd.Series(["", "", ""])

# Generate tags, gender, category, sub-category, size scale, brand colour id, autofills inventory, syncs manufacture codes across metafields, variant metafields; season, barcode and sale/new, generate local market price
def run_transformations(df):

    """Handles formatting, SKU/Season/Sale syncs, and Inventory auto-fill."""
    
    # Load Expected Tags Mapping
    template_file = "expected_tags.xlsx"
    tag_lookup = {}
    if os.path.exists(template_file):
        temp_df = pd.read_excel(template_file)
        # Create a dictionary: { "Type": ["Tag1", "Tag2"] }
        tag_lookup = {
            str(r.get('Type', r.get('Product Type'))).strip(): 
            [t.strip() for t in str(r.get('Tags', '')).split(',') if t.strip()]
            for _, r in temp_df.iterrows()
        }
    def generate_all_tags(row):
        product_type = str(row.get("Type", "")).strip()
        vendor = str(row.get("Vendor", "")).strip()
        season = str(row.get("Metafield: custom.product_season [single_line_text_field]", "")).strip()
        
        # 1. Start with tags from the Excel mapping
        final_tags = tag_lookup.get(product_type, [])
        
        # 2. Add Vendor and Season tags
        if vendor: final_tags.append(vendor)
        if season: final_tags.append(season)
        
        # 3. Clean up: Remove duplicates and join with commas
        # We use dict.fromkeys to preserve order while removing duplicates
        return ", ".join(list(dict.fromkeys(final_tags)))

    # Apply the automation
    df["Tags"] = df.apply(generate_all_tags, axis=1)

    # Split Type into FF categories
    df[["Metafield: custom.gender [single_line_text_field]", "Metafield: custom.category [single_line_text_field]", "Metafield: custom.sub_category [single_line_text_field]"]] = df["Type"].apply(split_t)

    # Assign Size scale
    df["Metafield: custom.size_scale [single_line_text_field]"] = df.apply(assign_size_scale, axis=1)

    # Auto-fill Inventory
    inventory_cols = ["Inventory Available: Defective", "Inventory Available: Marais Men - Chadstone", "Inventory Available: Marais Men - QV", "Inventory Available: Marais Women - Bourke", "Inventory Available: Marais Women - QV", "Inventory Available: Photoshoot", "Inventory Available: Warehouse"]
    for col in inventory_cols: df[col] = 0
    df["Variant Inventory Tracker"] = "shopify"

    # Sync Codes
    m_code = "Metafield: my_fields.manufacture_code"
    if m_code in df.columns:
        df["Metafield: my_fields.supplier_code [single_line_text_field]"] = df[m_code]
        df["Variant Metafield:custom.manufacture_code[single_line_text_field]"] = df[m_code]
    try:
        df["Metafield: custom.brand_color_id [single_line_text_field]"] = df[m_code].apply(extract_brand_color_id)

    except ValueError as e:
        st.error(f"🛑 Brand Color ID Error: {e}")
        st.stop()

    # Sync Season, Sale, and SKU to Barcode
    df["Variant Metafield: custom.season [single_line_text_field]"] = df.get("Metafield: custom.product_season [single_line_text_field]", "")
    df["Variant Metafield: custom.new_sale [single_line_text_field]"] = df.get("Metafield: custom.new_sale [single_line_text_field]", "")
    df["Variant Barcode"] = df.get("Variant SKU", "")
    
    if m_code in df.columns and "Option2 Value" in df.columns:
        df["FULLCODE"] = (df[m_code].astype(str) + df["Option2 Value"].astype(str)).str.replace(" ", "", regex=False)

    # Local Price Calculation — LMP standard = 1.35 × Compare At Price (fallback: Variant Price)
    _lmp_price = pd.to_numeric(df["Variant Price"].astype(str).str.replace(r'[^\d.]', '', regex=True), errors='coerce')
    _lmp_compare = pd.to_numeric(df.get("Variant Compare At Price", pd.Series(index=df.index, dtype="object")).astype(str).str.replace(r'[^\d.]', '', regex=True), errors='coerce')
    _lmp_base = _lmp_compare.where(_lmp_compare.notna() & (_lmp_compare > 0), _lmp_price)
    df["Metafield: custom.local_market_price [single_line_text_field]"] = (_lmp_base * 1.35).round(2)

    df.rename(columns={"HS Code": "Variant HS Code"}, inplace=True)
    return df

def extract_brand_color_id(x):
    x = str(x).strip()
    parts = x.split()

    if len(parts) < 2:
        raise ValueError(f"Invalid manufacture_code format: '{x}' (expected at least 2 parts)")

    return parts[-1]


if uploaded_file:

    df = pd.read_excel(uploaded_file)

    st.success("File loaded successfully ✅")
    st.write(f"Rows: {len(df)}")

    # ---------------- RUN PIPELINE ----------------

    with st.spinner("Running validations..."):

        validate_vendors(df)
        validate_duplicate_skus(df)
        
        validate_cost_currency_format(df)

        df = run_transformations(df)
        validate_size_scale(df)
        validate_tags_and_type(df)

        columns_in_order = [
           "Command", "Title", "Vendor", "Type", "Tags", "Body HTML", "Status", "Published", "Option1 Name", "Option1 Value", 
            "Option2 Name", "Option2 Value", "Variant SKU", "Variant Barcode", "Variant Price", "Variant Compare At Price", "Variant Cost",
            "Inventory Available: Defective", "Inventory Available: Marais Men - Chadstone",
            "Inventory Available: Marais Men - QV", "Inventory Available: Marais Women - Bourke", "Inventory Available: Marais Women - QV",
            "Inventory Available: Photoshoot", "Inventory Available: Warehouse", "Variant Inventory Tracker", 
            "Metafield: my_fields.manufacture_code", "Metafield: my_fields.supplier_code [single_line_text_field]", 
            "Variant Metafield:custom.manufacture_code[single_line_text_field]", "Metafield: custom.brand_color_id [single_line_text_field]", 
            "Metafield: custom.product_season [single_line_text_field]", "Variant Metafield: custom.season [single_line_text_field]", 
            "Metafield: custom.gender [single_line_text_field]", "Metafield: custom.category [single_line_text_field]", 
            "Metafield: custom.sub_category [single_line_text_field]", "Metafield: custom.size_scale [single_line_text_field]", 
            "Metafield: custom.local_market_price [single_line_text_field]", "Metafield: custom.made_in [single_line_text_field]", 
            "Metafield: custom.new_sale [single_line_text_field]", "Variant Metafield: custom.new_sale [single_line_text_field]", "Variant Metafield: Variant.cost_price [single_line_text_field]",
            "Variant Metafield: Variant.gtin [single_line_text_field]", "Variant HS Code", "Metafield: title_tag [string]"
        ]

        for col in columns_in_order:
            if col not in df.columns:
                df[col] = ""

        check_mandatory_empty_cells(df, columns_in_order)
        report_typos(df)
        errors = validate_data_and_log_errors(df)
        if errors:
            output = io.BytesIO()
            pd.DataFrame(errors).to_excel(output, index=False)
            output.seek(0)

            st.download_button(
                label="⬇️ Download Error Report",
                data=output,
                file_name="VALIDATION_ERRORS_REPORT.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )

            st.stop()

        output_name = "processed.xlsx"
        df[columns_in_order].to_excel(output_name, index=False)

    st.success("Processing complete 🎉")

    # ---------------- DOWNLOAD ----------------
    with open(output_name, "rb") as f:
        st.download_button(
            "⬇️ Download processed file",
            f,
            file_name=output_name
        )
    total_errs=len(errors)
    st.info(f"Validation issues found: {total_errs}")
    if errors:
        output = io.BytesIO()
        pd.DataFrame(errors).to_excel(output, index=False)
        output.seek(0)

        st.download_button(
            label="⬇️ Download Error Report",
            data=output,
            file_name="VALIDATION_ERRORS_REPORT.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )

        st.stop()
