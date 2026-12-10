"""Sportswear Company S.p.A. Order Confirmation adapter (Stone Island).

The ERP prints one confirmation per PDF, A4 portrait, EUR with decimal commas ("1.234,56"), after two pages of
season notes and before the terms. Every page carries its own "Page n of m" (the notes are not counted). Each order
line is three rows:

    1  ZZS99Z900001 ZP001  SHIRTS        ZC001  NR   6   100,00               600,00
    Size  XS   S    M    L    XL   XXL  3X
    Qty             2    2    1    1

(line, model, part, description, colour, unit of measure, quantity, unit price, discount, amount). The Qty row prints
only the sizes ordered, so each quantity is given to the size cell above it by its x-centre, never by its order: a
line whose size run starts later ("S M L ...") prints its cells further left, on the same columns. Every quantity
must sit within TOL of a cell of its own line's Size row, and no cell may take two.

The model is printed whole (12 characters). The store's manufacture_code keeps it in two forms (lesson
stone-island-two-manufacture-code-generations): the model without its 5-character season prefix, then the part and
the colour ("Z900001ZP001 ZC001" for model ZZS99Z900001), or the whole model ("ZZS99Z900001ZP001 ZC001"). So
`style` is the model from its 6th character and `style_alt` the whole model, for a config with join_key
"{style}{fabric} {colour}" and join_key_alt "{style_alt}{fabric} {colour}". `model` keeps the model as printed.

The totals block prints Taxable, Giveaways, Total Qty and Total. The gate compares the lines to Taxable and to Total
Qty; a Total other than Taxable (a tax or charge) or any Giveaways amount is refused, never spread over the lines, and
so is any amount in the Discount column.

The document prints no HS code, barcode, origin or composition.
"""
import re

from .otb import FORMATS, GateError, NotLayout, eur, gate_problems, xc  # noqa: F401  (GateError re-exported)

TOL = 6.0
ROW_TOL = 3.0
MODEL = re.compile(r"[A-Z0-9]{12}")
CODE5 = re.compile(r"[A-Z0-9]{5}")
AMOUNT = FORMATS["eu"][0]
DOC_NO = re.compile(r"\b(\d{4,6}/[A-Z]{1,4}/\d{1,8})\b")
SEASON_PREFIX = 5
# the order-line table header, x0 as measured on the real layout
HEADER = {"Line": 10.8, "Style": 52.4, "Description": 187.4, "Color": 296.1, "UoM": 327.8, "Quantity": 356.0,
          "Un.": 409.4, "Discount": 462.5, "Amount": 519.2}
# column bands by x-centre
X_LINE, X_MODEL, X_PART = (0, 32), (32, 92.5), (92.5, 130)
X_DESC, X_COLOUR, X_UOM = (130, 290), (290, 324), (324, 350)
X_QTY, X_PRICE, X_DISC, X_AMOUNT = (350, 395), (395, 452), (452, 505), (505, 600)
LAYOUT_HINT = ("If this is Stone Island's order confirmation and its layout changed, tick 'Read the OC with AI' and "
               "build again (the box needs oc_supplier in the brand's config).")


def rows_of(words, tol=ROW_TOL):
    rows = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if rows and w["top"] - rows[-1][0] <= tol:
            rows[-1][1].append(w)
        else:
            rows.append([w["top"], [w]])
    return [(t, sorted(r, key=lambda w: w["x0"])) for t, r in rows]


def text(row):
    return " ".join(w["text"] for w in row)


def band(row, lo_hi):
    lo, hi = lo_hi
    return [w for w in row if lo <= xc(w) < hi]


def is_table_header(row):
    return row[0]["text"] == "Line" and {"Style", "Quantity", "Amount"} <= {w["text"] for w in row}


def is_line_head(row):
    return (len(row) >= 5 and row[0]["text"].isdigit() and xc(row[0]) < X_LINE[1]
            and any(MODEL.fullmatch(w["text"]) for w in band(row, X_MODEL)))


def is_footer(row):
    t = text(row)
    return t.startswith("SPORTSWEAR COMPANY") or t == "Total"


def _header_problems(doc, pno, row):
    have = {w["text"]: w["x0"] for w in row}
    return [f"{doc} p{pno}: table header '{k}' at x={have.get(k)}, expected {x} (layout changed)"
            for k, x in HEADER.items() if k not in have or abs(have[k] - x) > 3]


def _first_page_fields(d, rows, t):
    """Season, collection and label from the words under the 'Season' and 'Collection' headings; proposal and
    currency from 'Order Proposal Reference Currency'."""
    for i, (_, row) in enumerate(rows[:-1]):
        names = [w["text"] for w in row]
        if "Season" in names and "Collection" in names:
            s = next(w for w in row if w["text"] == "Season")
            c = next(w for w in row if w["text"] == "Collection")
            under = rows[i + 1][1]
            d["season_text"] = " ".join(w["text"] for w in under if s["x0"] - 2 <= w["x0"] < c["x0"] - 2) or None
            coll = [w["text"] for w in under if w["x0"] >= c["x0"] - 2]
            d["season_code"] = coll[0] if coll else None
            d["label"] = " ".join(coll[1:]) or None
            break
    m = re.search(r"(\d+)\s+Of\s+(\d\d/\d\d/\d{4})\s+([A-Z]{3})\b", t)
    if m:
        d["proposal"], d["proposal_date"], d["currency"] = m.groups()
    m = re.search(r"Customer\s+(\S+)", t)
    d["customer"] = m.group(1) if m else None


def store_season(season_text):
    """'SPRING/SUMMER 2027' -> 'S/S 27'; 'FALL/WINTER 2026' -> 'F/W 26'; else None."""
    m = re.fullmatch(r"(SPRING/SUMMER|FALL/WINTER|AUTUMN/WINTER)\s+20(\d\d)", (season_text or "").upper())
    return f"{'S/S' if m.group(1).startswith('S') else 'F/W'} {m.group(2)}" if m else None


def parse(pdf_path):
    """Parse a Sportswear Company (Stone Island) order-confirmation PDF. Returns (docs, problems)."""
    import pdfplumber

    docs, problems = {}, []
    with pdfplumber.open(pdf_path) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            t = page.extract_text() or ""
            rows = rows_of(page.extract_words())
            head_at = next((i for i, (_, r) in enumerate(rows) if is_table_header(r)), None)
            m = DOC_NO.search(t)
            if head_at is None or m is None or "Order Confirmation" not in t:
                continue
            doc = m.group(1)
            d = docs.get(doc)
            if d is None:
                d = docs[doc] = dict(doc=doc, date=None, lines=[], pages=[], page_marks=[], currency=None,
                                     collection=None, label=None, issuer=None, season=None, season_text=None,
                                     season_code=None, gender=None, total_qty=None, net=None, gross=None,
                                     _stream=[], _totals=None)
            if d["date"] is None:
                dm = re.search(re.escape(doc) + r"\s+(?:Date\s+)?(\d\d/\d\d/\d{4})", t)
                d["date"] = dm.group(1) if dm else None
            if d["season_text"] is None and "Collection" in t:
                _first_page_fields(d, rows, t)
            im = re.search(r"(?m)^(.+?S\.P\.A\.)\s+Administrative Office", t)
            if im and d["issuer"] is None:
                d["issuer"] = im.group(1).strip()
            pm = re.search(r"Page\s+(\d+)\s+of\s+(\d+)", t) or re.search(r"\bPage\b.*?\n.*?\b(\d+) of (\d+)\b", t)
            if pm:
                d["page_marks"].append((int(pm.group(1)), int(pm.group(2))))
            d["pages"].append(pno)
            problems += _header_problems(doc, pno, rows[head_at][1])
            for i in range(head_at + 1, len(rows)):
                row = rows[i][1]
                if is_footer(row):
                    if text(row) == "Total":
                        d["_totals"] = (pno, [r for _, r in rows[i:]])
                    break
                d["_stream"].append((pno, row))
    out = list(docs.values())
    for d in out:
        problems += _read(d, d.pop("_stream"))
        problems += _totals(d, d.pop("_totals"))
        problems += _page_problems(d)
        d["season"] = store_season(d["season_text"])
        d["collection"] = " ".join(x for x in (d["label"], d["season_text"]) if x) or None
    return out, problems + gate_problems(out)


def _page_problems(d):
    marks = d.pop("page_marks")
    if not marks:
        return [f"{d['doc']}: no 'Page n of m' on its order pages"]
    of = {m for _, m in marks}
    if len(of) != 1:
        return [f"{d['doc']}: its pages say 'of' {sorted(of)}"]
    seen = [n for n, _ in marks]
    if len(set(seen)) != len(seen):
        return [NotLayout(f"{d['doc']}: page(s) {sorted({n for n in seen if seen.count(n) > 1})} printed twice")]
    gaps = [n for n in range(1, min(of) + 1) if n not in seen]
    # the trailing pages are the terms, which carry no table: only a gap before the last order page is missing lines
    missing = [n for n in gaps if n < max(seen)]
    return [f"{d['doc']}: order page(s) {missing} of {min(of)} are not in this file"] if missing else []


def _read(d, stream):
    problems, i, expect = [], 0, 1
    while i < len(stream):
        pno, row = stream[i]
        if not is_line_head(row):
            problems.append(f"{d['doc']} p{pno}: row '{text(row)[:60]}' is not part of an order line")
            i += 1
            continue
        j = i + 1
        while j < len(stream) and not is_line_head(stream[j][1]):
            j += 1
        line, probs = _line(d, pno, row, stream[i + 1:j])
        problems += probs
        if line:
            if line["line_no"] != expect:
                problems.append(f"{d['doc']}: line {line['line_no']} follows line {expect - 1}: "
                                f"line(s) missing or out of order")
            expect = line["line_no"] + 1
            d["lines"].append(line)
        i = j
    return problems


def _amount(tag, w, what, problems):
    if not AMOUNT.fullmatch(w["text"]):
        problems.append(f"{tag}: {what} '{w['text']}' is not an amount printed as 1.234,56")
        return None
    return eur(w["text"])


def _line(d, pno, head, block):
    n = int(head[0]["text"])
    model = next(w["text"] for w in band(head, X_MODEL) if MODEL.fullmatch(w["text"]))
    tag = f"{d['doc']} p{pno} line {n} {model}"
    problems = []

    def one(lo_hi, pat, what):
        ws = [w for w in band(head, lo_hi) if re.fullmatch(pat, w["text"])]
        if len(ws) != 1 or len(band(head, lo_hi)) != 1:
            problems.append(f"{tag}: {what} column holds '{text(band(head, lo_hi))}'")
            return None
        return ws[0]

    part = one(X_PART, CODE5.pattern, "part")
    colour = one(X_COLOUR, CODE5.pattern, "colour")
    uom = one(X_UOM, r"[A-Z]{2,3}", "unit of measure")
    qty_w = one(X_QTY, r"\d{1,3}(?:\.\d{3})*", "quantity")
    price_w = one(X_PRICE, r".+", "unit price")
    amount_w = one(X_AMOUNT, r".+", "amount")
    disc = band(head, X_DISC)
    if disc:
        problems.append(NotLayout(f"{tag}: a discount '{text(disc)}' is printed; the tool takes no discount from an "
                                  "order confirmation, ask Colwyn"))
    desc = [w["text"] for w in band(head, X_DESC)]
    qty = int(qty_w["text"].replace(".", "")) if qty_w else None
    price = _amount(tag, price_w, "unit price", problems) if price_w else None
    amount = _amount(tag, amount_w, "amount", problems) if amount_w else None
    pairs, k = [], 0
    while k < len(block):
        _, row = block[k]
        first = row[0]["text"]
        if first == "Size":
            nxt = block[k + 1][1] if k + 1 < len(block) else []
            if not nxt or nxt[0]["text"] != "Qty":
                problems.append(f"{tag}: Size row with no Qty row under it")
            else:
                pairs.append((row[1:], nxt[1:]))
                k += 1
        elif first == "Qty":
            problems.append(f"{tag}: Qty row with no Size row above it")
        elif all(X_DESC[0] <= xc(w) < X_DESC[1] for w in row):
            desc += [w["text"] for w in row]   # a description wrapped onto a row of its own
        else:
            problems.append(f"{tag}: row '{text(row)[:60]}' is not part of the line")
        k += 1
    if len(pairs) != 1:
        problems.append(f"{tag}: {len(pairs)} Size/Qty grids, expected 1")
    sizes, run = {}, []
    for size_row, qty_row in pairs:
        cells = [(w["text"], xc(w)) for w in size_row]
        run += [s for s, _ in cells]
        hit = {}
        for w in qty_row:
            if not w["text"].isdigit():
                problems.append(f"{tag}: Qty cell '{w['text']}' is not a number")
                continue
            best, dist = min(((s, abs(xc(w) - x)) for s, x in cells), key=lambda c: c[1])
            if dist > TOL:
                problems.append(f"{tag}: qty {w['text']}@{xc(w):.1f} is {dist:.1f}pt from size column {best}")
                continue
            if best in hit:
                problems.append(f"{tag}: two quantities under size {best}")
                continue
            hit[best] = int(w["text"])
        for s, q in hit.items():
            if q:
                sizes[s] = sizes.get(s, 0) + q
    if None in (part, colour, qty, price, amount) or not pairs:
        return None, problems
    return dict(line_no=n, style=model[SEASON_PREFIX:], style_alt=model, model=model, fabric=part["text"],
                colour=colour["text"], colour_code=colour["text"], colour_name=None,
                product_class=" ".join(desc) or None, description=" ".join(desc) or None, um=uom["text"] if uom
                else None, sizes=sizes, size_run=run, qty=qty, price=price, line_value=amount,
                deliver_from=None, deliver_to=None, page=pno), problems


def _totals(d, found):
    """Taxable, Giveaways, Total Qty and Total, each the value right-aligned under its own heading."""
    if found is None:
        return [f"{d['doc']}: no totals block"]
    pno, rows = found
    rows = rows[:next((i for i, r in enumerate(rows) if text(r).startswith("SPORTSWEAR COMPANY")), len(rows))]
    problems = []
    heads = next((r for r in rows if {"Taxable", "Giveaways"} <= {w["text"] for w in r}), None)
    if heads is None:
        return [f"{d['doc']} p{pno}: no 'Taxable Giveaways Total Qty' row"]
    words = [w for r in rows for w in r]

    def under(head, pat):
        return [w for w in words if w["top"] > head["top"] + 2 and abs(w["x1"] - head["x1"]) <= 3
                and re.fullmatch(pat, w["text"])]

    named = {w["text"]: w for w in heads}
    total_head = rows[0][0]
    taxable, gifts = under(named["Taxable"], AMOUNT.pattern), under(named["Giveaways"], r".+")
    tq = under(named["Qty"], r"[\d.]+") if "Qty" in named else []
    total = under(total_head, AMOUNT.pattern)
    if len(taxable) != 1 or len(tq) != 1 or len(total) != 1:
        return [f"{d['doc']} p{pno}: totals block not read (Taxable {[w['text'] for w in taxable]}, Total Qty "
                f"{[w['text'] for w in tq]}, Total {[w['text'] for w in total]})"]
    d["net"] = d["gross"] = eur(taxable[0]["text"])
    d["total_qty"] = int(tq[0]["text"].replace(".", ""))
    d["printed_total"] = eur(total[0]["text"])
    if gifts and any(not AMOUNT.fullmatch(w["text"]) or eur(w["text"]) for w in gifts):
        problems.append(NotLayout(f"{d['doc']}: Giveaways {gifts[0]['text']} printed; giveaways are not lines of the "
                                  "order and the tool will not guess their units or cost, ask Colwyn"))
    if abs(d["printed_total"] - d["net"]) > 0.005:
        problems.append(NotLayout(f"{d['doc']}: Total {d['printed_total']:,.2f} is not the Taxable {d['net']:,.2f} "
                                  "(a tax or charge on top of the goods); the tool will not spread it over the lines, "
                                  "ask Colwyn"))
    return problems


def doc_label(d):
    """The collection's label: the words after the season code under 'Collection' ("STONE ISLAND")."""
    return d.get("label")


def parse_checked(pdf_path):
    docs, problems = parse(pdf_path)
    if problems:
        raise GateError(problems)
    if not docs:
        raise GateError(["no order confirmations found"])
    return docs


def by_size_rows(docs):
    out = []
    for d in docs:
        cur = d.get("currency") or "EUR"
        for l in d["lines"]:
            for size, q in l["sizes"].items():
                out.append({"Order confirmation": d["doc"], "Collection": d["collection"],
                            "Line no.": l["line_no"], "Style": l["model"], "Fabric": l["fabric"],
                            "Colour": l["colour"], "Product Class": l["product_class"],
                            "Size": size, "Qty": q, f"Price {cur}": l["price"],
                            f"Value {cur}": q * l["price"]})
    return out


def totals(docs):
    lines = [l for d in docs for l in d["lines"]]
    return dict(docs=len(docs), lines=len(lines),
                units=sum(l["qty"] for l in lines),
                value=round(sum(l["line_value"] for l in lines), 2),
                printed_units=sum(d.get("total_qty") or 0 for d in docs),
                printed_value=round(sum(d.get("net") or 0 for d in docs), 2))
