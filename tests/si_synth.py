"""Synthetic Sportswear Company (Stone Island) order-confirmation PDF, for oc/adapters/stoneisland.py.

No real order data: every code, quantity and price is invented. Words sit at the x positions measured on the real
layout: the table header, the line columns, the size cells at a fixed 22.4pt pitch from x 45.1, and the totals block
right-aligned under its headings. A notes page comes first and a terms page last, as on the real file.
"""
from oc_synth import Page, write

W, H, SIZE = 595.0, 822.0, 6.0   # Helvetica at the real 7.5 runs wider than the real font
CELL_X = [45.1 + 22.4 * k for k in range(12)]
RTW = ["XS", "S", "M", "L", "XL", "XXL", "3X"]
PANTS = ["26", "27", "28", "29", "30", "31", "32", "33", "34", "36", "38", "40"]
DOC = "99999/SI/0001"
# (model, part, description, colour, size run, {size: qty}, unit price as printed)
LINES = [
    ("ZZS99Z900001", "ZP001", "SHIRTS", "ZC001", RTW, {"M": 2, "L": 2, "XL": 1, "XXL": 1}, "100,00"),
    ("ZZS99Z900002", "ZP002", "JACKET", "ZC002", RTW, {"XS": 1, "S": 2, "M": 1}, "1.250,00"),
    ("ZZS99Z900003", "ZP003", "TROUSERS", "ZC001", PANTS, {"30": 1, "32": 2}, "150,00"),
    ("ZZS99Z900004", "ZP004", "BELT BAG", "ZC001", ["UN"], {"UN": 3}, "80,00"),
    ("ZZS99Z900005", "ZP005", "CREW NECK", "ZC003", RTW[1:], {"L": 1}, "200,00"),
]
PAGE_OF = [3, 3]   # the line pages of the 3 pages the confirmation counts (the terms page is its 3rd)


def eu(v):
    whole, cents = f"{v:.2f}".split(".")
    return f"{int(whole):,}".replace(",", ".") + "," + cents


def num(s):
    return float(s.replace(".", "").replace(",", "."))


def _banner(p, n):
    p.text(6.0, 0, f"SPRING/SUMMER 2099 0000101/03/2099C999999 {n:03d}TEST CUSTOMER", 4)


def _footer(p):
    p.text(14.5, 783, "SPORTSWEAR COMPANY S.P.A.")
    p.text(151.0, 783, "Administrative Office")
    p.text(279.1, 783, "Registered Office")
    p.text(14.5, 796, "test@example.com")


def _table_header(p, top):
    for word, x in (("Line", 10.8), ("Style", 52.4), ("Reference", 71.0), ("Description", 187.4), ("Color", 296.1),
                    ("UoM", 327.8), ("Quantity", 356.0), ("Un.", 409.4), ("Price", 422.6), ("Discount", 462.5),
                    ("Amount", 519.2)):
        p.text(x, top, word)


def _line(p, top, n, line, shift=0.0, discount=None, qty=None, amount=None):
    model, part, desc, colour, run, sizes, price = line
    units = sum(sizes.values())
    p.centre(18.4, top, str(n))
    p.text(42.6, top, model)
    p.text(94.0, top, part)
    p.centre(207.0, top, desc)
    p.text(296.1, top, colour)
    p.text(330.4, top, "NR")
    p.right(372.2, top, str(units if qty is None else qty))
    p.right(436.9, top, price)
    if discount:
        p.right(492.0, top, discount)
    p.right(547.2, top, amount or eu(units * num(price)))
    p.text(16.9, top + 17, "Size")
    p.text(17.6, top + 28, "Qty")
    for k, s in enumerate(run):
        p.centre(CELL_X[k], top + 17, s)
    first = True
    for k, s in enumerate(run):
        if sizes.get(s):
            p.centre(CELL_X[k] + (shift if first else 0.0), top + 28, str(sizes[s]))
            first = False


def si_pdf(path, lines=LINES, shift=None, discount=None, giveaways=None, total=None, qty=None, amount=None,
           drop_page=None, number_from=1, page_of=PAGE_OF):
    """Notes page, two order pages (lines 1-3, then 4-5 and the totals), terms page.
    shift=(line, dx) moves that line's first quantity; discount=(line, text) prints a discount; qty=(line, n) and
    amount=(line, text) misprint a line's quantity or amount; giveaways and total print those amounts; drop_page=1 or
    2 leaves that order page out."""
    notes, p1, p2, terms = (Page(W, H, SIZE) for _ in range(4))
    notes.text(20, 40, "Dear Customer, please take note of the following about the Order Confirmations")
    notes.text(20, 52, "Line Style Reference Description Color 1 ZZS990000000 Z0000 NOTE Z0000 NR 9 1,00 9,00")

    _banner(p1, 1)
    p1.text(11.5, 62, "Invoicing Customer C999999")
    p1.text(312.3, 65, "Season")
    p1.text(436.3, 65, "Collection")
    p1.text(312.3, 77, "SPRING/SUMMER 2099")
    p1.text(436.3, 77, "S99")
    p1.text(452.0, 77, "STONE ISLAND")
    p1.text(312.3, 89, "Order Proposal Reference")
    p1.text(437.0, 90, "Currency")
    p1.text(312.3, 102, "900001 Of 01/02/2099")
    p1.text(437.0, 102, "EUR")
    p1.text(313.0, 115, "Order Confirmation Number")
    p1.text(437.4, 115, "Order Confirmation Date")
    p1.text(313.0, 128, DOC)
    p1.text(437.4, 128, "01/03/2099")
    p1.text(11.5, 217, "Company ID Purchase Order")
    p1.text(530.5, 216, "Page")
    p1.text(11.5, 230, "VAT No/TAX Id ABN 00 000")
    p1.text(529.2, 229, f"{page_of[0] - 2} of {page_of[1]}")
    _table_header(p1, 272)

    _banner(p2, 2)
    p2.text(315.7, 14, "Order Confirmation Number")
    p2.text(465.4, 14, f"Page {page_of[0] - 1} of {page_of[1]}")
    p2.text(315.7, 33, "Doc. Nr.")
    p2.text(405.5, 33, DOC)
    p2.text(465.4, 33, "Date")
    p2.text(521.0, 33, "01/03/2099")
    _table_header(p2, 92)

    value = 0.0
    for i, line in enumerate(lines):
        n = number_from + i
        page, top = (p1, 288 + 44 * i) if i < 3 else (p2, 108 + 44 * (i - 3))
        _line(page, top, n, line, shift=shift[1] if shift and shift[0] == n else 0.0,
              discount=discount[1] if discount and discount[0] == n else None,
              qty=qty[1] if qty and qty[0] == n else None, amount=amount[1] if amount and amount[0] == n else None)
        value += sum(line[5].values()) * num(line[6])
    units = sum(sum(l[5].values()) for l in lines)
    p2.right(575.0, 740, "Total")   # each heading right-aligned over its value, as printed
    p2.right(137.1, 757, "Taxable")
    p2.right(265.5, 757, "Giveaways")
    p2.right(409.6, 757, "Total Qty")
    p2.right(575.0, 764, total or eu(value))
    p2.right(137.1, 767, eu(value))
    if giveaways:
        p2.right(265.5, 767, giveaways)
    p2.right(409.7, 767, str(units))
    _footer(p1)
    _footer(p2)

    _banner(terms, 3)
    terms.text(20, 40, "GENERAL TERMS AND CONDITIONS OF SALE")
    terms.text(20, 52, "1. These General Terms and Conditions of Sale regulate the Order Confirmation")
    pages = [notes] + [p for k, p in ((1, p1), (2, p2)) if k != drop_page] + [terms]
    return write(path, pages)
