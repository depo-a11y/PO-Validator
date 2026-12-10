"""Synthetic Sportswear Company (Stone Island) ERP order export (.xlsx), for oc/adapters/stoneisland.py.

No real order data: every code, name, quantity and price is invented. The columns are the export's own headers, in
its order, including the ones the reader ignores and the headers printed twice; one row per size, zero-quantity sizes
included, as the export prints them.
"""
import datetime

import openpyxl

HEAD = ["Order #", "Order type", "Date", "Agent", "DescAgente", "Customer code", "Comp. Name", "Address", "Shop",
        "Comp. Name", "Season", "DescSeason", "Line", "Descr. Line", "Price List", "DescList", "Delivery Code",
        "Delivery", "Row", "Style", "Style Description", "Varying", "Fabric", "Fabric Description", "Model Anag.",
        "Color", "Color descr.", "Merchandising category", "Description", "Collection", "Collection", "Theme",
        "Theme", "Note", "No Qty", "Size range", "Size", "Qty", "Price", "Value", "Disc.%", "Value net Disc.",
        "Currency", "Style ST3K", "Gender", "Gender descr.", "Carryover", "MOrder", "Label code", "Special",
        "MiniMe", "Down", "Limitations", "MustBuy", "Lookbook", "Core Package", "Fur Type", "",
        "Visual Merchandising", "Visual Merchandising", "Cancelled", "Disabled Product", "Bulk excluded", "Product",
        "BI excluded", "Timeout excluded", "Row Creation date", "Row Creation time", "Minimum order not respected",
        None]
RTW = ["XS", "S", "M", "L", "XL", "XXL", "3X"]
PANTS = ["26", "28", "30", "32", "34"]
# (row, style, varying, description, fabric, colour, colour name, size run, {size: qty}, price, carryover, cancelled)
LINES = [
    (1, "Z9001", "01", "CARDIGAN", "ZP001", "ZC001", "BLACK", RTW, {"S": 2, "M": 3, "L": 1}, 100, True, 0),
    (2, "Z9002", "02", "JACKET", "ZP002", "ZC002", "NAVY BLUE", RTW, {"M": 1, "L": 1}, 1250, False, 0),
    (4, "Z9003", "03", "TROUSERS", "ZP003", "ZC001", "BLACK", PANTS, {"30": 1, "32": 2}, 150, False, 0),
    (5, "Z9004", "04", "BELT BAG", "ZP004", "ZC001", "BLACK", ["UN"], {"UN": 3}, 80, False, 0),
    (9, "Z9005", "05", "HOODIE", "ZP005", "ZC003", "IVORY", RTW, {"M": 2, "L": 2}, 200, False, 1),
]
MODEL = "ZZS99"


def si_export(path, lines=LINES, season="20992", season_words="FALL / WINTER", label="STONE ISLAND", currency="EUR",
              edit=None, drop=()):
    """Write the export; edit(row_dict) may change any size row (keyed by header) before it is written."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(HEAD)
    for row, style, var, desc, fabric, colour, cname, run, sizes, price, carry, cancelled in lines:
        for size in run:
            q = sizes.get(size, 0)
            r = {h: None for h in HEAD if h}
            r.update({"Order #": 99001, "Order type": "1", "Date": datetime.datetime(2099, 1, 2, 9, 30),
                      "Customer code": "XX0000", "Comp. Name": "EXAMPLE SHOP", "Season": season,
                      "DescSeason": season_words, "Line": "Z15", "Descr. Line": label, "Row": row, "Style": style,
                      "Style Description": desc, "Varying": var, "Fabric": fabric, "Fabric Description": "EXAMPLE CLOTH",
                      "Model Anag.": MODEL, "Color": colour, "Color descr.": cname, "Description": "EXAMPLE",
                      "No Qty": False, "Size": size, "Qty": q, "Price": price, "Value": q * price, "Disc.%": "0",
                      "Value net Disc.": q * price, "Currency": currency, "Style ST3K": MODEL + style + var,
                      "Gender descr.": "MAN", "Carryover": carry, "Cancelled": cancelled, "Disabled Product": 0,
                      "Product": MODEL + style + var + fabric})
            if edit:
                edit(r)
            out, seen = [], set()
            for h in HEAD:
                if h in seen or not h:
                    out.append(None)
                    continue
                seen.add(h)
                out.append(None if h in drop else r.get(h))
            ws.append(out)
    if drop:
        for c in ws[1]:
            if c.value in drop:
                c.value = "Renamed"
    wb.save(path)
    return path
