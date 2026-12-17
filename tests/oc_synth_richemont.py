"""Synthetic Richemont order confirmations for oc/adapters/richemont.py, on oc_synth's writer.

Every code, name, price, quantity, number and EAN here is invented, the years are 2099, and every EAN is in GS1's
200 range (restricted circulation, never a product's). The text sits where the real print puts it: A4, the article
code at x=14, the description at 116, the quantity right-aligned at 257, the unit at 278, and the RSP*, Wholesale and
Total amounts right-aligned at 409, 470 and 553 under headers that end there.
"""
from oc_synth import Page, write

W, H, SIZE = 595.0, 842.0, 7.5
LABEL = "TËST MAISON SAS"
DOC, DATE, CUSTOMER, EMAIL = "990000001", "01/02/2099", "990001", "ar.test@maison.test"
# (article code, description rows, size, qty, RSP*, wholesale): one size of one colour of one style per article
ARTICLES = [
    ("ZZ9P0001Z001ZZ0136", ["TEST PANTS DENIM,", "NOIR TEST, 36"], 1, 1234.0, 456.78),
    ("ZZ9P0001Z001ZZ0138", ["TEST PANTS DENIM,", "NOIR TEST, 38"], 2, 1234.0, 456.78),
    ("ZZ9V0002W002ZZ0236", ["TEST JACKET, ECRU, 36"], 2, 2345.0, 1012.34),
    ("ZZ1S0003ZZ003Z03U", ["TEST GOATSKIN,", "BEIGE TEST 2, TU"], 1, 1573.0, 417.9),
    ("ZZ9V0004D004ZZ04S", ["TEST TRUCKER DENIM,", "TEST WASH, S"], 1, 987.0, 388.91),
    ("ZZ9V0004D004ZZ04M", ["TEST TRUCKER DENIM,", "TEST WASH, M"], 3, 987.0, 388.91),
    ("ZZ9V0005W005ZZ0540", ["TEST BIKER JACKET, NOIR,", "40"], 1, 2687.0, 984.33),
]
HEADER = [("Article", "left", 14.0), ("Description", "left", 110.0), ("QTY", "right", 259.0), ("Unit", "right", 286.0),
          ("RSP*", "right", 409.0), ("Wholesale", "right", 470.0), ("Total", "right", 553.0)]


def ean(n):
    """An invented EAN-13 in the 200 range with its GS1 check digit."""
    body = f"200{n:09d}"
    s = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(body))
    return body + str((10 - s % 10) % 10)


def fmt_amount(v, fmt):
    us = f"{v:,.2f}"
    return us if fmt == "us" else us.replace(",", " ").replace(".", ",")


def fmt_count(n, fmt):
    us = f"{n:,d}"
    return us if fmt == "us" else us.replace(",", " ")


def _head(p, k, n, label, customer, first):
    x = 14.0 if first else 28.0
    p.text(x, 133.9, label)
    p.text(x + 269, 133.9, f"ORDER CONFIRMATION {DOC} {DATE}")
    p.text(28.0, 170.8, "Sold-to :")
    p.text(298.0, 170.8, "Ship-to :")
    for top, s in ((180.9, "TEST RETAILER PTY LTD"), (189.4, "1 Test Street"), (197.9, "Testville 9999")):
        p.text(28.0, top, s)
        p.text(298.0, top, s)
    p.text(x, 243.2, f"Customer Number: {customer}")
    p.text(x, 251.7, "PO Number: TEST RTW 99")
    p.text(x, 260.2, "PO date: 01.01.2099")
    if first:
        p.text(298.0, 243.2, "Finance Dpt. Contact:")
        p.text(298.0, 251.7, f"AR Test / Email: {EMAIL}")
        p.text(x, 268.7, "Payment terms: 30 days net")
        p.text(x, 277.2, "Delivery window: 01.02.2099 - 31.03.2099 departure from warehouse")
        p.text(x, 285.7, "Incoterms : CIP AT BROKER DESTINATION")
    else:
        p.text(x, 268.7, "Incoterms : CIP AT BROKER DESTINATION")
    p.text(160.0, 742.8, "TEST MAISON SAS - 1 rue de Test, 99999 Paris. France")
    p.text(46.0, 754.8, "SAS AU CAPITAL DE 1 EURO. R.C.S. TEST 999 999 999")
    p.right(539.0, 799.5, f"Page {k}/{n}")


def _table_head(p, top, shift):
    for word, side, x in HEADER:
        x += shift.get(word, 0.0)
        (p.text if side == "left" else p.right)(x, top, word)
    p.right(470.0, top + 8.5, "Price")
    p.right(553.0, top + 8.5, "Price")


def richemont_pdf(path, articles=ARTICLES, fmt="eu", per_page=4, label=LABEL, customer=CUSTOMER, amounts=None,
                  total=None, sub=None, footnote=True, shift=None, nudge=None, drop_page=None, other_customer=None,
                  eans=None, title=None, split_block=False, currency="EUR"):
    """A confirmation of `articles`, `per_page` articles a page. Faults: `amounts` {(article index, column): printed
    text} for RSP*/whl/total, `total` and `sub` printed in place of the TOTAL value and the SUBTOTAL (units, value),
    no RRP `footnote`, `shift` {header word: dx} moving a column's header and `nudge` {rsp, whl or total: dx} its
    amounts, `drop_page` (left out of the PDF),
    `other_customer` {page: number}, `eans` {article index: printed EAN}, `title` printed in place of the head's
    'ORDER CONFIRMATION' row on every page, `split_block` (the last article of page 1 has its EAN on page 2),
    `currency` printed on the TOTAL row."""
    amounts, shift, nudge = amounts or {}, shift or {}, nudge or {}
    other_customer, eans = other_customer or {}, eans or {}
    chunks = [list(range(i, min(i + per_page, len(articles)))) for i in range(0, len(articles), per_page)]
    n = len(chunks) + 1    # a last page with only the head and the terms
    pages, units, value = [], 0, 0.0
    for k in range(1, n + 1):
        p = Page(W, H, SIZE)
        _head(p, k, n, label, other_customer.get(k, customer), k == 1)
        if title:
            p.ops = [op for op in p.ops if "ORDER CONFIRMATION" not in op and f"({label}) Tj" not in op]
            p.text(14.0 if k == 1 else 28.0, 133.9, title)
        pages.append(p)
        if k == n:
            p.text(14.0, 333.1, "Authorization : test terms, no order lines on this page.")
            continue
        _table_head(p, 313.2, shift)
        top = 332.2
        if split_block and k == 2:   # the EAN row of page 1's last article heads page 2's table body
            p.text(14.0, top, "EAN:")
            p.text(35.0, top, eans.get(pending, ean(pending + 1)))
            top += 29.5
        for i in chunks[k - 1]:
            code, desc, qty, rsp, whl = articles[i]
            line_total = round(qty * whl, 2)
            units, value = units + qty, round(value + line_total, 2)
            cells = {"rsp": fmt_amount(rsp, fmt), "whl": fmt_amount(whl, fmt), "total": fmt_amount(line_total, fmt)}
            cells.update({c: t for (j, c), t in amounts.items() if j == i})
            p.text(14.0, top, code)
            p.text(116.0, top, desc[0])
            p.right(257.0, top, fmt_count(qty, fmt))
            p.text(278.0, top, "PC")
            for col, x1 in (("rsp", 409.0), ("whl", 470.0), ("total", 553.0)):
                p.right(x1 + nudge.get(col, 0.0), top, cells[col])
            for row in desc[1:]:
                top += 8.5
                p.text(116.0, top, row)
            if split_block and k == 1 and i == chunks[0][-1]:
                pending = i
                continue
            top += 10.5
            p.text(14.0, top, "EAN:")
            p.text(35.0, top, eans.get(i, ean(i + 1)))
            top += 19.0
        if k == len(chunks):
            top += 8.0
            su, sv = sub or (fmt_count(units, fmt), fmt_amount(value, fmt))
            p.text(14.0, top, "SUBTOTAL")
            p.right(254.0, top, su)
            p.right(553.0, top, sv)
            top += 18.4
            p.text(14.0, top, "TOTAL")
            p.right(553.0, top, f"{currency} {total or fmt_amount(value, fmt)}")
            if footnote:
                top += 31.5
                p.text(14.0, top, '(*) The column RSP* gives the "Recommended Retail Price (VAT incl.)", for '
                                  "information only.")
    if drop_page:
        pages.pop(drop_page - 1)
    write(path, pages)
    return path
