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

The same reader takes Sportswear Company's ERP order export (.xlsx, "Orders_<date>_<order>.xlsx"): one row per size
under one header row, with the order number, the season as a code and in words ("20272", "FALL / WINTER"), the line
("STONE ISLAND"), the model in parts (season prefix "Model Anag.", Style, Varying; "Style ST3K" whole), Fabric, Color,
Size, Qty, Price, Value, Disc.% and Value net Disc., and a Cancelled flag. It is the order as entered, not the brand's
confirmation: the confirmation can still drop lines it will not produce, so every export says so in a WARN. A line
flagged Cancelled is not ordered: it is left out and named, with its units and value, in the Checks. The gates are the
PDF's: qty x price = value on every row, no discount, one order, season, line and currency per file, and every row of
a line naming the same product, colour and price. The export prints no totals, so they are the lines' own and the
Checks say so. It prints no issuer either (issuer_printed False): the config's oc_supplier is checked on the PDF, and
the export is held to its oc_label. Row numbers have gaps where lines were taken out of the proposal, so no gap is refused.
"""
import datetime
import os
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


# ---- the ERP order export (.xlsx) --------------------------------------------------------------------------------
EXPORT_HEADERS = ("Order #", "Date", "Season", "DescSeason", "Descr. Line", "Row", "Style", "Style Description",
                  "Varying", "Fabric", "Fabric Description", "Model Anag.", "Color", "Color descr.", "Size", "Qty",
                  "Price", "Value", "Disc.%", "Value net Disc.", "Currency", "Style ST3K", "Gender descr.",
                  "Carryover", "Cancelled", "Disabled Product", "Product")
EXPORT_SEASON = re.compile(r"20(\d\d)([12])")
EXPORT_HALF = {"1": ("S/S", "SPRING / SUMMER", "SPRING/SUMMER"), "2": ("F/W", "FALL / WINTER", "FALL/WINTER")}
EXPORT_KIND = "Order source"   # service.SOURCE_CHECK
EXPORT_GENDER = "MAN"


def _flag(v):
    return {0: False, 1: True, False: False, True: True, "0": False, "1": True}.get(v)


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def parse_export(path):
    """Parse a Sportswear Company (Stone Island) ERP order export. Returns (docs, problems)."""
    import openpyxl

    name = os.path.basename(path)
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as e:
        return [], [NotLayout(f"{name}: not a readable .xlsx ({type(e).__name__})")]
    rows = list(wb.worksheets[0].iter_rows(values_only=True)) if wb.worksheets else []
    wb.close()
    head = [str(h).strip() if h is not None else "" for h in (rows[0] if rows else ())]
    missing = [h for h in EXPORT_HEADERS if head.count(h) != 1]
    if missing:
        return [], [NotLayout(f"{name}: not Stone Island's order export: header(s) {missing} missing or repeated")]
    ix = {h: head.index(h) for h in EXPORT_HEADERS}
    recs = [{h: r[i] if i < len(r) else None for h, i in ix.items()}
            for r in rows[1:] if any(c not in (None, "") for c in r)]
    if not recs:
        return [], [NotLayout(f"{name}: an order export with no rows")]
    problems = []
    for h in ("Order #", "Season", "DescSeason", "Descr. Line", "Currency"):
        vals = sorted({str(r[h]).strip() for r in recs})
        if len(vals) != 1:
            problems.append(NotLayout(f"{name}: {len(vals)} values of {h} ({', '.join(vals[:4])}); one order per file"))
    if problems:
        return [], problems
    r0 = recs[0]
    doc = str(r0["Order #"]).strip()
    sm = EXPORT_SEASON.fullmatch(str(r0["Season"]).strip())
    words = re.sub(r"\s+", " ", str(r0["DescSeason"]).strip().upper())
    season = season_text = None
    if not sm or words not in EXPORT_HALF[sm.group(2)][1:]:
        problems.append(NotLayout(f"{doc}: season {r0['Season']!r} and {r0['DescSeason']!r} do not agree on a season"))
    else:
        half = EXPORT_HALF[sm.group(2)]
        season, season_text = f"{half[0]} {sm.group(1)}", f"{half[2]} 20{sm.group(1)}"
    date = r0["Date"]
    d = dict(doc=doc, date=date.strftime("%d/%m/%Y") if isinstance(date, datetime.datetime) else None, lines=[],
             pages=[], currency=str(r0["Currency"]).strip(), label=str(r0["Descr. Line"]).strip(), issuer=None,
             season=season, season_text=season_text, season_code=str(r0["Season"]).strip(), gender=None,
             source="order export", file=name, notes=[], cancelled=[], issuer_printed=False,
             recomputed=["totals (the export prints none)"])
    d["collection"] = " ".join(x for x in (d["label"], season_text) if x) or None
    by_row = {}
    for r in recs:
        tag = f"{doc} row {r['Row']} {r['Product']} {r['Size']}"
        qty, price, value, net = _num(r["Qty"]), _num(r["Price"]), _num(r["Value"]), _num(r["Value net Disc."])
        if None in (qty, price, value, net) or qty < 0 or qty != int(qty):
            problems.append(f"{tag}: Qty, Price, Value or Value net Disc. is not a number "
                            f"({r['Qty']!r}, {r['Price']!r}, {r['Value']!r}, {r['Value net Disc.']!r})")
            continue
        if _num(r["Row"]) is None:
            problems.append(f"{tag}: Row {r['Row']!r} is not a number")
            continue
        disc = str(r["Disc.%"] if r["Disc.%"] is not None else "0").strip()
        if not re.fullmatch(r"0+(?:[.,]0+)?", disc) or abs(value - net) > 0.005:
            problems.append(NotLayout(f"{tag}: a discount ({disc}%, value {value} net {net}) is in the order; the tool "
                                      "takes no discount from an order, ask Colwyn"))
        if abs(qty * price - value) > 0.005:
            problems.append(f"{tag}: {int(qty)} x {price} = {qty * price:.2f} != line value {value}")
        cancelled, disabled = _flag(r["Cancelled"]), _flag(r["Disabled Product"])
        if cancelled is None or disabled is None or _flag(r["Carryover"]) is None:
            problems.append(f"{tag}: Cancelled, Disabled Product or Carryover is {r['Cancelled']!r}, "
                            f"{r['Disabled Product']!r}, {r['Carryover']!r}, not a yes or no")
            continue
        if disabled:
            problems.append(NotLayout(f"{tag}: the product is Disabled in the order; ask Colwyn"))
        if str(r["Gender descr."]).strip().upper() != EXPORT_GENDER:
            problems.append(NotLayout(f"{tag}: gender {r['Gender descr.']!r}; the reader takes men's lines only, ask "
                                      "Colwyn"))
        model = str(r["Style ST3K"]).strip()
        if model != f"{r['Model Anag.']}{r['Style']}{r['Varying']}" or not MODEL.fullmatch(model) \
                or str(r["Product"]).strip() != model + str(r["Fabric"]).strip() \
                or not CODE5.fullmatch(str(r["Fabric"]).strip()) or not CODE5.fullmatch(str(r["Color"]).strip()):
            problems.append(f"{tag}: Style ST3K {model!r}, Product {r['Product']!r}, Fabric {r['Fabric']!r} and Color "
                            f"{r['Color']!r} do not make one model")
            continue
        by_row.setdefault(int(r["Row"]), []).append(dict(r, Qty=int(qty), Price=price, _net=net, _cancelled=cancelled))
    for n in sorted(by_row):
        rs = by_row[n]
        key = {(r["Product"], r["Color"], r["Price"], r["_cancelled"], _flag(r["Carryover"])) for r in rs}
        sizes = [str(r["Size"]).strip() for r in rs]
        if len(key) != 1 or len(set(sizes)) != len(sizes):
            problems.append(f"{doc} row {n}: its size rows name more than one product, colour, price or flag, or a "
                            "size twice")
            continue
        r = rs[0]
        model, fabric, colour = str(r["Style ST3K"]).strip(), str(r["Fabric"]).strip(), str(r["Color"]).strip()
        qty, value = sum(x["Qty"] for x in rs), round(sum(x["_net"] for x in rs), 2)
        tag = f"row {n} {model}{fabric} {colour}"
        if r["_cancelled"]:
            d["cancelled"].append(dict(line_no=n, product=model + fabric, colour=colour, qty=qty, value=value))
            continue
        if not qty:
            d["notes"].append(f"{doc} {tag} orders no units and was left out")
            continue
        desc = str(r["Style Description"] or "").strip() or None
        d["lines"].append(dict(
            line_no=n, style=model[SEASON_PREFIX:], style_alt=model, model=model, fabric=fabric, colour=colour,
            colour_code=colour, colour_name=str(r["Color descr."] or "").strip() or None, product_class=desc,
            description=desc, fabrication=str(r["Fabric Description"] or "").strip() or None, um=None,
            sizes={str(x["Size"]).strip(): x["Qty"] for x in rs if x["Qty"]}, size_run=sizes, qty=qty,
            price=float(r["Price"]), line_value=value, carryover=_flag(r["Carryover"]), deliver_from=None,
            deliver_to=None, page=None))
    if d["cancelled"]:
        c = d["cancelled"]
        d["notes"].append(f"{doc}: {len(c)} line(s) flagged Cancelled were left out, {sum(x['qty'] for x in c)} units, "
                          f"{d['currency']} {sum(x['value'] for x in c):,.2f} ("
                          + ", ".join(f"row {x['line_no']} {x['product']} {x['colour']}" for x in c[:8])
                          + (" and more" if len(c) > 8 else "") + ")")
    d["total_qty"] = sum(l["qty"] for l in d["lines"])
    d["net"] = d["gross"] = round(sum(l["line_value"] for l in d["lines"]), 2)
    out = [d] if d["lines"] else []
    if not out:
        problems.append(NotLayout(f"{doc}: no line of the order is left to read"))
    return out, problems + gate_problems(out)


def reader_row(brand_cfg):
    return ("read by the built-in reader for Sportswear Company's Stone Island layouts: the Order Confirmation PDF by "
            "its text's position, or the ERP order export (.xlsx) by its column headers; no AI was used")


def reader_warnings(docs):
    """[(check, detail)]: a WARN for each order read from the ERP order export, which is not the confirmation."""
    return [(EXPORT_KIND, f"{d['doc']} was read from Stone Island's order export ({d['file']}), not its Order "
                          "Confirmation: the confirmation can still drop lines it will not produce, or change them. "
                          "Check the draft against the Order Confirmation when it comes.")
            for d in docs if d.get("source") == "order export"]


def parse_any(path):
    ext = os.path.splitext(str(path))[1].lower()
    if ext == ".xlsx":
        return parse_export(path)
    if ext == ".pdf":
        return parse(path)
    return [], [NotLayout(f"{os.path.basename(str(path))}: Stone Island's reader takes the Order Confirmation .pdf or "
                          "the order export .xlsx")]


def parse_checked(pdf_path):
    docs, problems = parse_any(pdf_path)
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
