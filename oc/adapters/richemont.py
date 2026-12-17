"""Richemont order confirmation adapter: the confirmation Richemont's maisons print (Azzedine Alaïa SAS).

One confirmation per PDF, A4 portrait. Every page is headed by the maison, the title, the confirmation's number and
its date on one row ("TEST MAISON SAS ORDER CONFIRMATION 990000001 01/02/2099"), then Sold-to and Ship-to, Customer
Number, PO Number, PO date and Incoterms; the first page also prints Payment terms, the Delivery window (one date or
a range) and the maison's Finance contact with an email address. Each page ends "Page k/N". Then one table:

    Article             Description            QTY   Unit       RSP*   Wholesale      Total
                                                                           Price      Price
    ZZ9Z0001Z001ZZ0136  TEST PANTS DENIM,        1    PC   1 234,00     456,78     456,78
                        NOIR, 36
    EAN: 2000000000015

and after the last article "SUBTOTAL <units> <value>" and "TOTAL <currency> <value>". A last page can carry only
the head and the terms.

An article is one size of one colour of one style. Its code runs the style, a 3-character colour code and a size
suffix together, and the style's length varies, so the code is read from its end: the suffix is the size printed as
the description's last field ("36", "S"; "TU" is "U" in the code), the colour code the three characters before it,
the style the rest. A code that does not end with its size's suffix, or ends with both "TU" and "U", is refused,
never cut at a guessed length. The description is "<description>, <colour name>, <size>" over as many rows as it
needs. The articles of one style and colour at one price are one line, with their sizes and an EAN per size.

Amounts are right-aligned under their headers. The maisons print "1 234,56" (the text layer splits it into two
words at the space) and "1,234.56"; every amount of one confirmation must be in one of those two forms, and is
read by that form only. An amount in neither, or a confirmation that mixes them, is refused: no decimal mark is
guessed. Quantities are counts in the same form.

Gates: each article's total is its quantity x its wholesale price; each EAN carries a valid GS1 check digit; TOTAL
equals SUBTOTAL (a discount or charge is refused, never spread over the lines); then otb.gate_problems: the lines
reproduce SUBTOTAL's units and TOTAL's value.

RSP* is the recommended retail price, in the confirmation's currency, when the confirmation's footnote names the
column "Recommended Retail Price": `rrp`, which the draft names in the Review and uses as a price only in AUD.

Identity: `issuer` is the domain of the Finance contact's email (richemont.com), `label` the maison printed before
ORDER CONFIRMATION, `customer_number` the Customer Number. Every page must print the same maison, number and
Customer Number, and the pages run Page 1/N to N/N. Given the brand config, parse_checked refuses a Customer Number
other than its `oc_customer` as an identity problem: a confirmation the maison sent another retailer has the same
issuer and label. A maison's shipping invoice or credit note is refused as not an order confirmation.
"""
import re
import unicodedata

from .otb import GateError, NotLayout, gate_problems  # noqa: F401  (GateError re-exported)

ROW_TOL = 3.0
TOL = 4.0
MID = 290.0    # the head's two columns: Sold-to and the order fields left, Ship-to and the Finance contact right
TITLE = re.compile(r"(.+?) ORDER CONFIRMATION (\d{6,}) (\d\d/\d\d/\d{4})")
OTHER = re.compile(r"(.+?) (Shipping invoice|Invoice|Proforma invoice|Credit note|Debit note) (\d{6,})(?: \S+)?")
PAGE = re.compile(r"Page (\d+)/(\d+)")
HEADER = ["Article", "Description", "QTY", "Unit", "RSP*", "Wholesale", "Total"]
CODE = re.compile(r"(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{8,30}")
EAN = re.compile(r"\d{13}")
CUR = re.compile(r"[A-Z]{3}")
FORMATS = {"1 234,56": (re.compile(r"\d{1,3}(?: \d{3})*,\d\d"), " ", ","),
           "1,234.56": (re.compile(r"\d{1,3}(?:,\d{3})*\.\d\d"), ",", ".")}
COUNTS = {"1 234,56": re.compile(r"\d{1,3}(?: \d{3})*"), "1,234.56": re.compile(r"\d{1,3}(?:,\d{3})*")}
SUFFIX = {"TU": "U"}   # a printed size whose suffix in the article code is not the size itself
RRP_NOTE = "Recommended Retail Price"
AMOUNTS = ("rsp", "whl", "total")
NAMES = dict(qty="QTY", unit="Unit", rsp="RSP*", whl="Wholesale Price", total="Total Price")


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


def nfc(s):
    return unicodedata.normalize("NFC", s)


def number_form(s):
    """'1 234,56' or '1,234.56': the one form the amount is printed in, else None."""
    forms = [k for k, (pat, _, _) in FORMATS.items() if pat.fullmatch(s)]
    return forms[0] if len(forms) == 1 else None


def amount(s, form):
    _, thousands, mark = FORMATS[form]
    return round(float(s.replace(thousands, "").replace(mark, ".")), 2)


def ean_ok(e):
    """A valid GS1 check digit (the 13th digit) on a 13-digit EAN."""
    total = sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(e[:12]))
    return (10 - total % 10) % 10 == int(e[12])


def split_code(code, size):
    """(style, colour code, suffix) of an article code whose printed size is `size`, else None: the code must end with
    exactly one of the size and its suffix (SUFFIX), with a 3-character colour code and a style of 4 or more before."""
    ends = {s for s in (size, SUFFIX.get(size)) if s and code.endswith(s)}
    if len(ends) != 1:
        return None
    suffix = ends.pop()
    cut = len(code) - len(suffix)
    if cut - 3 < 4:
        return None
    return code[:cut - 3], code[cut - 3:cut], suffix


def _field(lines, pat):
    for s in lines:
        m = re.search(pat, s)
        if m:
            return m
    return None


def page_head(rows):
    """The page's head, or None when the page has none: dict(label, doc, date, page, of, fields..., columns, body)."""
    k = next((k for k, (_, r) in enumerate(rows) if TITLE.fullmatch(text(r))), None)
    if k is None:
        return None
    m = TITLE.fullmatch(text(rows[k][1]))
    h = next((j for j, (_, r) in enumerate(rows) if j > k and [w["text"] for w in r] == HEADER), None)
    pg = next((PAGE.fullmatch(text(r)) for _, r in rows if PAGE.fullmatch(text(r))), None)
    head = rows[k + 1:h]
    left = [" ".join(w["text"] for w in r if w["x0"] < MID) for _, r in head]
    right = [" ".join(w["text"] for w in r if w["x0"] >= MID) for _, r in head]

    def g(pat):
        x = _field(left, pat)
        return x.group(1).strip() if x else None
    win = _field(left, r"^Delivery window:\s*(\d\d\.\d\d\.\d{4})(?:\s*-\s*(\d\d\.\d\d\.\d{4}))?")
    mail = _field(right, r"Email:\s*\S+@([\w-]+(?:\.[\w-]+)+)$")
    out = dict(label=nfc(m.group(1)), doc=m.group(2), date=m.group(3), page=int(pg.group(1)) if pg else None,
               of=int(pg.group(2)) if pg else None, customer_number=g(r"^Customer Number:\s*(\S+)$"),
               po=g(r"^PO Number:\s*(.+)$"), po_date=g(r"^PO date:\s*(\S+)$"),
               payment_terms=g(r"^Payment terms:\s*(.+)$"), incoterms=g(r"^Incoterms\s*:\s*(.+)$"),
               delivery_window=(win.group(1), win.group(2) or win.group(1)) if win else None,
               issuer=mail.group(1).lower() if mail else None, columns=None, body=[], price_row=None)
    if h is not None:
        out["columns"] = {w["text"]: w for w in rows[h][1]}
        nxt = rows[h + 1][1] if h + 1 < len(rows) else []
        out["price_row"] = bool(nxt) and all(w["text"] == "Price" for w in nxt)
        out["body"] = rows[h + 2:] if out["price_row"] else rows[h + 1:]
    return out


def bands(cols):
    """Each body column's x extent from the table header: a word is in a column when it lies inside its band."""
    a, d, q, u, r, w, t = (cols[k] for k in HEADER)
    return dict(desc=(d["x0"] - 8, q["x0"]), qty=(q["x0"] - 8, q["x1"] + 6), unit=(u["x0"] - 8, u["x1"] + 8),
                rsp=(u["x1"] + 8, r["x1"] + TOL), whl=(r["x1"] + TOL, w["x1"] + TOL),
                total=(w["x1"] + TOL, t["x1"] + TOL))


def column(w, bnds):
    return next((k for k, (lo, hi) in bnds.items() if lo <= w["x0"] and w["x1"] <= hi), None)


def _new_doc(head):
    keep = ("label", "doc", "date", "customer_number", "po", "po_date", "payment_terms", "incoterms",
            "delivery_window", "issuer")
    d = {k: head[k] for k in keep}
    win = head["delivery_window"] or (None, None)
    d.update(of=head["of"], currency=None, collection=None, season=None, gender=None, total_qty=None, gross=None,
             net=None, pages=[], lines=[], deliver_from=win[0], deliver_to=win[1], _seen=[], _arts=[], _open=None,
             _sub=None, _total=None, _done=False, _text=[], _clean=True)
    return d


def parse(pdf_path):
    """Parse a Richemont order-confirmation PDF. Returns (docs, problems)."""
    import pdfplumber

    with pdfplumber.open(pdf_path) as pdf:
        return parse_words([page.extract_words() for page in pdf.pages])


def parse_words(pages):
    """The confirmations in a PDF's words, one list per page. Returns (docs, problems)."""
    docs, problems, d, foreign, refused = [], [], None, [], set()
    for pno, words in enumerate(pages, 1):
        rows = rows_of(words)
        head = page_head(rows)
        if head is None:
            other = next((m for _, r in rows[:3] for m in [OTHER.fullmatch(text(r))] if m), None)
            if other and other.group(3) not in refused and any(text(r).startswith("Customer Number") for _, r in rows):
                refused.add(other.group(3))
                problems.append(NotLayout(f"p{pno}: {nfc(other.group(1))}'s {other.group(2)} {other.group(3)}, "
                                          "not an order confirmation"))
            foreign.append(pno)
            d = None
            continue
        before = len(problems)
        tag = f"{head['doc']} p{pno}"
        if head["page"] is None:
            problems.append(f"{tag}: no 'Page k/N' at the foot of the page")
            head["page"], head["of"] = (d["_seen"][-1] + 1, d["of"]) if d and d["doc"] == head["doc"] else (1, 1)
        if d is None or d["doc"] != head["doc"] or head["page"] == 1:
            if head["page"] != 1:
                problems.append(NotLayout(f"{tag}: starts at Page {head['page']}/{head['of']}; page(s) "
                                          f"1-{head['page'] - 1} of that confirmation are not in the PDF"))
            if any(x["doc"] == head["doc"] for x in docs):
                problems.append(NotLayout(f"{tag}: this confirmation is printed twice in the PDF"))
            d = _new_doc(head)
            docs.append(d)
        elif head["page"] != d["_seen"][-1] + 1 or head["of"] != d["of"]:
            problems.append(NotLayout(f"{tag}: Page {head['page']}/{head['of']} follows Page {d['_seen'][-1]}/"
                                      f"{d['of']}; a page of the confirmation is missing or out of order"))
        for key in ("label", "customer_number"):
            if head[key] != d[key]:
                problems.append(NotLayout(f"{tag}: {key.replace('_', ' ')} {head[key]!r}, page 1 says {d[key]!r}"))
        d["_seen"].append(head["page"])
        d["pages"].append(pno)
        d["_text"] += [text(r) for _, r in rows]
        if head["columns"] is None:
            if not d["_done"]:
                problems.append(f"{tag}: no table header ({' '.join(HEADER)}) before the confirmation's TOTAL")
        else:
            if not head["price_row"]:
                problems.append(f"{tag}: no 'Price Price' row under the table header")
            problems += _body(d, tag, pno, head)
        d["_clean"] = d["_clean"] and len(problems) == before
    if not docs:
        return [], problems if problems or any(pages) else ["the PDF has no text layer (a scan?); this reader reads "
                                                             "printed text by position"]
    problems += [f"p{p}: no '... ORDER CONFIRMATION <number> <date>' head; the page belongs to no confirmation"
                 for p in foreign]
    for d in docs:
        clean, probs = d.pop("_clean"), _finish(d)
        problems += probs
        if clean and not probs:   # the gates only on a confirmation read without a problem: else they echo it
            problems += gate_problems([d])
    return docs, problems


def _body(d, tag, pno, head):
    """Read one page's table rows into d's articles; the rows end at the first that is no table row (the footer)."""
    cols, problems = head["columns"], []
    bnds = bands(cols)
    art_x = cols["Article"]["x0"]
    body = head["body"]
    end = len(body)
    for i, (_, row) in enumerate(body):
        first = row[0]
        lead = abs(first["x0"] - art_x) <= TOL
        if d["_done"]:
            if lead and CODE.fullmatch(first["text"]):
                problems.append(f"{tag}: article {first['text']} after the confirmation's TOTAL")
            continue
        if lead and CODE.fullmatch(first["text"]):
            if d["_open"]:
                problems.append(f"{tag}: article {d['_open']['code']} has no EAN row")
            d["_open"], probs = _article(tag, pno, row, bnds, cols)
            problems += probs
        elif lead and first["text"] == "EAN:":
            problems += _ean(d, tag, row, cols)
        elif lead and first["text"] in ("SUBTOTAL", "TOTAL"):
            if d["_open"]:
                problems.append(f"{tag}: article {d['_open']['code']} has no EAN row")
                d["_open"] = None
            problems += _totals(d, tag, row, bnds, cols)
        elif d["_open"] and all(column(w, bnds) == "desc" for w in row):
            d["_open"]["desc"] += [w["text"] for w in row]
        else:
            end = i
            break
    for _, row in body[end + 1:]:
        if abs(row[0]["x0"] - art_x) <= TOL and (CODE.fullmatch(row[0]["text"])
                                                 or row[0]["text"] in ("EAN:", "SUBTOTAL", "TOTAL")):
            problems.append(f"{tag}: '{text(row)[:40]}' below the unreadable row '{text(body[end][1])[:40]}'")
    return problems


def _cells(tag, row, bnds, cols, what):
    """{column: [words]} for a row's words after its first; a word in no column, or an amount not right-aligned under
    its header, is a problem."""
    got, problems = {k: [] for k in bnds}, []
    for w in row[1:]:
        k = column(w, bnds)
        if k is None:
            problems.append(f"{tag} {what}: '{w['text']}' at x={w['x0']:.0f} is under no column (layout changed)")
        else:
            got[k].append(w)
    for k, hdr in (("rsp", "RSP*"), ("whl", "Wholesale"), ("total", "Total")):
        if got[k] and abs(got[k][-1]["x1"] - cols[hdr]["x1"]) > TOL:
            problems.append(f"{tag} {what}: {NAMES[k]} '{' '.join(w['text'] for w in got[k])}' is not right-aligned "
                            f"under its header (layout changed)")
    return {k: " ".join(w["text"] for w in ws) or None for k, ws in got.items()}, problems


def _article(tag, pno, row, bnds, cols):
    code = row[0]["text"]
    got, problems = _cells(tag, row, bnds, cols, code)
    for k in ("qty", "unit", "whl", "total"):
        if not got[k]:
            problems.append(f"{tag} {code}: nothing under {NAMES[k]}")
    art = dict(code=code, tag=f"{tag} {code}", page=pno, desc=got["desc"].split() if got["desc"] else [],
               qty=got["qty"], unit=got["unit"], rsp=got["rsp"], whl=got["whl"], total=got["total"], ean=None,
               bad=bool(problems))
    return art, problems


def _ean(d, tag, row, cols):
    art = d["_open"]
    if art is None:
        return [f"{tag}: an EAN row with no article above it"]
    d["_open"] = None
    if len(row) != 2 or not EAN.fullmatch(row[1]["text"]) or row[1]["x1"] >= cols["Description"]["x0"]:
        return [f"{art['tag']}: EAN row '{text(row)}' is not 'EAN: <13 digits>'"]
    if not ean_ok(row[1]["text"]):
        return [NotLayout(f"{art['tag']}: EAN {row[1]['text']} fails its GS1 check digit (a misprint or a misread)")]
    art["ean"] = row[1]["text"]
    d["_arts"].append(art)
    return []


def _totals(d, tag, row, bnds, cols):
    got, problems = _cells(tag, row, bnds, cols, row[0]["text"])
    others = [k for k, v in got.items() if v and k not in (("qty", "total") if row[0]["text"] == "SUBTOTAL"
                                                             else ("total",))]
    if others:
        problems.append(f"{tag}: {row[0]['text']} row has '{' '.join(got[k] for k in others)}' outside its columns")
    if row[0]["text"] == "SUBTOTAL":
        if not got["qty"] or not got["total"]:
            return problems + [f"{tag}: SUBTOTAL row '{text(row)}' is not 'SUBTOTAL <units> <value>'"]
        d["_sub"] = (got["qty"], got["total"])
        return problems
    parts = (got["total"] or "").split(" ", 1)
    if len(parts) != 2 or not CUR.fullmatch(parts[0]):
        return problems + [f"{tag}: TOTAL row '{text(row)}' is not 'TOTAL <currency> <value>'"]
    d["currency"], d["_total"], d["_done"] = parts[0], parts[1], True
    return problems


def _finish(d):
    """Parse d's amounts in its one number form, check each article and group them into lines."""
    printed, doc = d.pop("_arts"), d["doc"]
    arts = [a for a in printed if not a["bad"]]
    text_ = " ".join(d.pop("_text"))
    open_, sub, total = d.pop("_open"), d.pop("_sub"), d.pop("_total")
    for k in ("_seen", "_done"):
        d.pop(k)
    problems = [f"{open_['tag']}: no EAN row"] if open_ else []
    if sub is None or total is None:
        return problems + [f"{doc}: no SUBTOTAL and TOTAL rows"]
    raws = [a[k] for a in arts for k in AMOUNTS if a[k]] + [sub[1], total]
    forms = {number_form(s) for s in raws}
    if None in forms:
        bad = next(s for s in raws if number_form(s) is None)
        return problems + [NotLayout(f"{doc}: amount '{bad}' is in no number format (decimal mark) the reader knows, "
                                     f"{' or '.join(FORMATS)}; it will not guess which mark is the decimal one")]
    if len(forms) > 1:
        return problems + [NotLayout(f"{doc}: number format (decimal mark): its amounts mix {' and '.join(FORMATS)}; "
                                     "the reader will not guess which is meant")]
    form = forms.pop()
    count = COUNTS[form]
    for a in arts:
        if a["qty"] is None or not count.fullmatch(a["qty"]):
            problems.append(f"{a['tag']}: quantity '{a['qty']}' is not a count")
            a["qty"] = None
    if not count.fullmatch(sub[0]):
        return problems + [f"{doc}: SUBTOTAL units '{sub[0]}' is not a count"]
    d["total_qty"] = int(sub[0].replace(FORMATS[form][1], ""))
    d["gross"], d["net"] = amount(sub[1], form), amount(total, form)
    if abs(d["gross"] - d["net"]) > 0.005:
        problems.append(NotLayout(f"{doc}: TOTAL {d['currency']} {total} is not the SUBTOTAL {sub[1]} (a discount or "
                                  "charge); it is not applied to any line"))
    labelled = RRP_NOTE in text_
    lines, seen = {}, set()
    for a in arts:
        if a["qty"] is None:
            continue
        qty = int(a["qty"].replace(FORMATS[form][1], ""))
        price, value = amount(a["whl"], form), amount(a["total"], form)
        rsp = amount(a["rsp"], form) if a["rsp"] else None
        if abs(qty * price - value) > 0.005:
            problems.append(f"{a['tag']}: {qty} x {price:,.2f} = {qty * price:,.2f} != line value {value:,.2f}")
        fields = " ".join(a["desc"]).split(", ")
        if len(fields) < 3 or not all(f.strip() for f in fields):
            problems.append(f"{a['tag']}: description '{' '.join(a['desc'])}' is not '<description>, <colour>, <size>'")
            continue
        size, cname, desc = fields[-1], fields[-2], ", ".join(fields[:-2])
        parts = split_code(a["code"], size)
        if parts is None:
            problems.append(f"{a['tag']}: the code does not end with one suffix for its size {size!r}, so the reader "
                            "cannot tell where its colour code starts")
            continue
        if a["code"] in seen:
            problems.append(NotLayout(f"{a['tag']}: article printed twice"))
            continue
        seen.add(a["code"])
        style, colour, _ = parts
        line = lines.get((style, colour, price, rsp))
        if line is None:
            line = lines[(style, colour, price, rsp)] = dict(
                style=style, fabric=None, colour=colour, colour_code=colour, colour_name=cname, description=desc,
                product_class=desc, made_in=None, composition=None, sizes={}, size_run=[], ean={}, articles={},
                qty=0, price=price, line_value=0.0, um=a["unit"],
                rrp=rsp if labelled else None, rrp_currency=d["currency"] if labelled and rsp else None,
                rrp_found=f"RSP* {d['currency']} {a['rsp']}" if labelled and rsp else None,
                rrp_note=None if labelled or rsp is None else f"RSP* {a['rsp']} not read as an RRP: no footnote names "
                                                              f"the column '{RRP_NOTE}'",
                deliver_from=d["deliver_from"], deliver_to=d["deliver_to"], page=a["page"])
        elif (cname, desc) != (line["colour_name"], line["description"]):
            problems.append(f"{a['tag']}: '{desc}, {cname}' where the style's other sizes print "
                            f"'{line['description']}, {line['colour_name']}'")
        line["sizes"][size] = qty
        line["size_run"].append(size)
        line["ean"][size] = a["ean"]
        line["articles"][size] = a["code"]
        line["qty"] += qty
        line["line_value"] = round(line["line_value"] + value, 2)
    for n, line in enumerate(lines.values(), 1):
        line["line_no"] = n
        d["lines"].append(line)
    if not printed:
        problems.append(f"{doc}: no order lines")
    return problems


def parse_checked(pdf_path, brand_cfg=None):
    """parse, raising GateError on any problem. Given the brand config, each confirmation's Customer Number is checked
    against its oc_customer: a mismatch, or a config naming none, is an identity problem (service.identity_problems)."""
    docs, problems = parse(pdf_path)
    if problems:
        raise GateError(problems)
    if not docs:
        raise GateError(["no order confirmations found"])
    if brand_cfg is not None:
        want = brand_cfg.get("oc_customer") or []
        want = [str(x).strip() for x in ([want] if isinstance(want, (str, int)) else want)]
        for d in docs:
            if d["customer_number"] in want:
                d["identity"] = f"Customer Number {d['customer_number']}, as the brand config names"
            else:
                d["identity_problems"] = [f"{d['doc']} is for Customer Number {d['customer_number']!r}, not "
                                          + (" or ".join(want) if want else "one the brand config names (it sets no "
                                                                             "oc_customer)")]
    return docs


def by_size_rows(docs):
    out = []
    for d in docs:
        cur = d.get("currency") or "EUR"
        for l in d["lines"]:
            for size, q in l["sizes"].items():
                out.append({"Order confirmation": d["doc"], "Line no.": l["line_no"], "Style": l["style"],
                            "Colour": l["colour"], "Colour name": l["colour_name"], "Size": size, "Qty": q,
                            "EAN": l["ean"].get(size), f"Price {cur}": l["price"], f"Value {cur}": q * l["price"]})
    return out


def totals(docs):
    lines = [l for d in docs for l in d["lines"]]
    return dict(docs=len(docs), lines=len(lines),
                units=sum(l["qty"] for l in lines),
                value=round(sum(l["line_value"] for l in lines), 2),
                printed_units=sum(d.get("total_qty") or 0 for d in docs),
                printed_value=round(sum(d.get("net") or 0 for d in docs), 2))
