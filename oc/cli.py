"""oc: Order Confirmation -> PO buy sheet -> PU (product upload) + delivery file.

    python -m oc draft    --oc OC.pdf --catalog export.csv --brand margiela --season "S/S 27" --out PO-draft.xlsx
                          [--cart CART.xlsx] [--prior PO-from-cart.xlsx]
    python -m oc draft    --cart CART.xlsx --catalog export.csv --brand margiela --season "S/S 27" --out PO-draft.xlsx
                          (no OC yet)
    python -m oc complete --po hand_PO.xlsx --oc OC.pdf --catalog export.csv --brand margiela --season "S/S 27"
                          --out PO.xlsx [--cart CART.xlsx]
    python -m oc finalize --po PO.xlsx --catalog export.csv --brand margiela --out-prefix <path-prefix>
                          [--season "S/S 27"]
    python -m oc reconcile --draft PO-draft.xlsx --po hand_PO.xlsx --oc OC.pdf --out accuracy.md
    python -m oc read     OC.pdf --brand-config brand.yaml [--reader ai] [--json out.json]

All inputs and outputs are files. Nothing here talks to Shopify, Matrixify or
Drive. The AI reader (`--reader ai`, or a brand config with adapter: ai) sends the
OC PDF to the Anthropic API and needs ANTHROPIC_API_KEY. So do `--ai-titles` (draft:
AI drafts NEW titles, colour words and colour family, amber) and `--ai-explain`
(draft, finalize: a refusal explained in plain English); without the key they do
nothing but say so. Exit code 1 means a gate failed; read the Checks sheet or the
message. The brand config is found by --brand-config, else $OC_BRAND_DIR, else
oc/brands/.

--season is the season of the order, as the store writes it (S/S 27, F/W 26): one the catalog's products carry or one
of the two after the newest. A brand config holds no season. draft and complete need it (every drafted row carries it,
and it gives new SKUs their season digits); finalize takes the PO's own, and refuses a --season the PO does not carry.
"""
import argparse
import json
import sys
from pathlib import Path

from . import brand as brandm
from . import catalog as catm
from . import history as histm
from . import service
from .poxlsx import FORMULA_CHECK

REPO = Path(__file__).resolve().parent.parent


def _common(args):
    sys.path.insert(0, str(REPO))
    import validator_core
    b = brandm.load(args.brand, args.brand_config)
    print(f"brand config: {b['_path']}")
    if getattr(args, "season", None) is not None:
        try:
            b = brandm.with_season(b, args.season)
        except brandm.BrandError as e:
            raise SystemExit(f"--season: {e}")
    try:
        cat = catm.load(args.catalog, b["vendor"])
    except catm.CatalogError as e:
        raise SystemExit(f"--catalog: {e}")
    if args.cmd in ("draft", "complete"):
        bad = service.season_rows(b, cat)
        if bad:
            raise SystemExit(bad[0]["Detail"])
        _, problem = brandm.season_cost(b)   # a session map resolves from the confirmations once read (_costed)
        if problem:
            raise SystemExit(problem)
    try:
        hist = histm.load(b["history"], b["vendor"])
    except ValueError as e:
        raise SystemExit(f"past season PO: {e}")
    tags = validator_core.load_tag_lookup(str(REPO / "expected_tags.xlsx"))
    return b, cat, hist, tags


NO_KEY = "no ANTHROPIC_API_KEY in the environment or the app's secrets"


def _explain(e):
    from .agent import explain
    if e is None:
        print(f"AI explanation is off: {NO_KEY}.")
        return
    print("AI explanation (check it):")
    print(explain.as_text(e))


def _read(args, b):
    """The OC through the brand's reader (or --reader ai), its reader and gate rows printed. Exits on a FAIL. An OC
    colour colour_codes lacks is no refusal: draft, complete and reconcile place or flag that line alone."""
    docs, checks, _ = service.read_oc(args.oc, b, getattr(args, "reader", None))
    _print_checks(checks)
    if docs is None:
        if getattr(args, "ai_explain", False):
            _explain(service.explain_draft(args.oc, checks, b))
        raise SystemExit(1)
    return docs, checks


def _costed(b, docs):
    b, problem = brandm.costed(b, docs=docs)
    if problem:
        raise SystemExit(problem)
    if brandm.session_note(b):
        print(brandm.session_note(b))
    return b


def _cart(args):
    if not getattr(args, "cart", None):
        return None
    from . import cart as cartm
    try:
        c = cartm.load(args.cart)
    except cartm.CartError as e:
        raise SystemExit(f"cart: {e}")
    print(f"cart: {c['label']}, sheet '{c['sheet']}', {len(c['rows'])} style-colours")
    return c


def _fails(checks):
    return [c for c in checks if c["Result"] == "FAIL"]


def _cart_order(args, b):
    """No OC yet: the cart is the order, UNCONFIRMED (oc/cartorder.py)."""
    from . import cartorder
    if not args.cart:
        raise SystemExit("give --oc, or --cart to draft from the selling-session cart before the OC arrives")
    docs, checks, cart = cartorder.read_order(args.cart, b)
    _print_checks(checks)
    if docs is None:
        raise SystemExit(1)
    return docs, checks, cart


def cmd_draft(args):
    from . import draft, poxlsx
    b, cat, hist, tags = _common(args)
    if args.oc:
        docs, rchecks = _read(args, b)
        cart = _cart(args)
    else:
        docs, rchecks, cart = _cart_order(args, b)
    b = _costed(b, docs)
    from . import cartorder
    prior = cartorder.read_prior(args.prior) if args.prior else None
    if prior and "fail" in prior:
        raise SystemExit(prior["fail"]["Detail"])
    titler = None
    if args.ai_titles:
        if service.agent_ready():
            from .agent import titles

            def titler(pending, R):
                return titles.run(pending, R)
        else:
            print(f"AI title drafting is off: {NO_KEY}; the tool's own titles, colour words and colour families stand.")
    describer = None
    if args.ai_describe:
        if service.agent_ready():
            from .agent import describe

            def describer(pending, R):
                return describe.run(pending, R)
        else:
            print(f"AI description drafting is off: {NO_KEY}; the tool's own descriptions stand.")
    rows, review, checks, fills = draft.build(docs, b, cat, hist, tags, cart=cart, titler=titler,
                                              describer=describer,
                                              prior_prices=prior["typed"] if prior else None)
    extra = None
    if prior:
        extra, check = cartorder.prior_sheet(prior, docs, b, cat)
        checks.append(check)
    _print_checks(checks)   # the reader's checks were printed as it read
    checks = rchecks + checks
    from .util import cost_currency
    header, rows, review, fills = cartorder.as_written(docs, poxlsx.PO_HEADER, rows, review, fills)
    poxlsx.write_po(args.out, header, rows, review, checks, fills, currency=cost_currency(b), extra=extra, brand=b)
    print(f"-> {args.out} ({len(rows)} rows)")
    if args.ai_explain and service.blocking(checks):
        _explain(service.explain_draft(args.oc, checks, b))
    return 1 if _fails(checks) else 0


def cmd_complete(args):
    from . import complete
    b, cat, hist, tags = _common(args)
    docs, _ = _read(args, b)
    b = _costed(b, docs)
    checks = complete.run(args.po, docs, b, cat, hist, tags, args.out,
                          price_overrides=_overrides(args.set_price), cart=_cart(args))
    _print_checks(checks)
    print("nothing written: the PO holds formulas" if checks[0]["Check"] == FORMULA_CHECK else f"-> {args.out}")
    return 1 if _fails(checks) else 0


def _overrides(items):
    out = {}
    for it in items or []:
        code, _, eur = it.rpartition("=")
        out[code.strip()] = float(eur)
    return out


def cmd_finalize(args):
    from . import finalize
    b, cat, hist, tags = _common(args)
    checks = finalize.run(args.po, b, cat, args.out_prefix)
    _print_checks(checks)
    if args.ai_explain and _fails(checks):
        _explain(service.explain_finalize(args.po, checks, b))
    return 1 if _fails(checks) else 0


def cmd_reconcile(args):
    from . import reconcile
    b = brandm.load(args.brand, args.brand_config)
    docs, _ = _read(args, b)
    ok = reconcile.run(args.draft, args.po, docs, args.out, args.allow_price or [], b)
    print(f"-> {args.out}")
    return 0 if ok else 1


def cmd_read(args):
    """Read and check an OC only: totals, problems and reader info (tokens, cost, seconds)."""
    from .adapters import otb
    b = brandm.load(args.brand_config) if args.brand_config and not args.brand else brandm.load(args.brand, args.brand_config)
    print(f"brand config: {b['_path']}")
    docs, checks, info = service.read_oc(args.oc, b, args.reader)
    _print_checks(checks)
    if docs is not None:
        t = otb.totals(docs)
        print(f"{t['docs']} confirmation(s), {t['lines']} lines, {t['units']} units, value {t['value']:,.2f} "
              f"(printed {t['printed_units']} units, {t['printed_value']:,.2f})")
        for d in docs:
            print(f"  {d['doc']}: {len(d['lines'])} lines, {d['total_qty']} units, net {d['net']:,.2f} {d['currency']}")
    if args.json:
        Path(args.json).write_text(json.dumps(dict(file=str(args.oc), reader=args.reader or b["adapter"],
                                                   ok=docs is not None and not _fails(checks), checks=checks,
                                                   info=info, docs=docs),
                                              indent=1, ensure_ascii=False, default=str))
        print(f"-> {args.json}")
    return 1 if docs is None or _fails(checks) else 0


def _print_checks(checks):
    for c in checks:   # the formula check's instruction comes after its list of columns: never cut
        d = str(c["Detail"])
        print(f"[{c['Result']:4}] {c['Check']}: {d if c['Check'] == FORMULA_CHECK else d[:300]}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m oc", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("draft", help="OC + catalog -> PO draft with Review and Checks sheets")
    d.add_argument("--oc", help="the order confirmation; without it, --cart is the order (UNCONFIRMED)")
    d.add_argument("--prior", help="a PO drafted before the OC (from the cart): a Changes sheet lists what the OC changed")
    d.add_argument("--catalog", required=True)
    d.add_argument("--brand", required=True)
    d.add_argument("--out", required=True)
    d.set_defaults(fn=cmd_draft)
    c = sub.add_parser("complete", help="fill the blanks of a PO someone started by hand")
    c.add_argument("--po", required=True)
    c.add_argument("--oc", required=True)
    c.add_argument("--catalog", required=True)
    c.add_argument("--brand", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--set-price", action="append", metavar="CODE=PRICE",
                   help="correct a wholesale price to the OC's (repeatable)")
    c.set_defaults(fn=cmd_complete)
    f = sub.add_parser("finalize", help="reviewed PO -> PU-new, PU-merge, delivery file")
    f.add_argument("--po", required=True)
    f.add_argument("--catalog", required=True)
    f.add_argument("--brand", required=True)
    f.add_argument("--out-prefix", required=True)
    f.set_defaults(fn=cmd_finalize)
    r = sub.add_parser("reconcile", help="compare a draft with a hand-built PO")
    r.add_argument("--draft", required=True)
    r.add_argument("--po", required=True)
    r.add_argument("--oc", required=True)
    r.add_argument("--brand", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--allow-price", action="append", metavar="CODE",
                   help="a code whose wholesale is known to differ (reported, not failed)")
    r.set_defaults(fn=cmd_reconcile)
    rd = sub.add_parser("read", help="read and check an OC only: totals, problems, reader info")
    rd.add_argument("oc")
    rd.add_argument("--brand", help="brand name (else the --brand-config file)")
    rd.add_argument("--json", help="write the docs, checks and reader info (with the AI's raw answer) here")
    rd.set_defaults(fn=cmd_read)
    for sp in (d, c, r, rd):
        sp.add_argument("--reader", choices=["ai"], help="read the OC with the AI reader whatever the brand's adapter")
    d.add_argument("--ai-titles", action="store_true",
                   help="AI drafts NEW titles, colour words and colour family (amber, check every one); "
                        "needs ANTHROPIC_API_KEY")
    d.add_argument("--ai-describe", action="store_true",
                   help="AI adds prose (adjective, second sentence, bullets) to the NEW descriptions the tool drafts, "
                        "each claim quoted from the product's own order-time fields (amber, check every one); "
                        "needs ANTHROPIC_API_KEY")
    for sp in (d, f):
        sp.add_argument("--ai-explain", action="store_true",
                        help="when the run is refused, AI explains why in plain English (it changes no check); "
                             "needs ANTHROPIC_API_KEY")
    for sp in (d, c):
        sp.add_argument("--cart", help="the brand's selling-session cart export (.xlsx): colour words, "
                                       "composition, made in; never quantities or prices")
    for sp in (d, c):
        sp.add_argument("--season", required=True, help="the season of this order as the store writes it, e.g. "
                                                        "\"S/S 27\": every row carries it and new SKUs take its digits")
    f.add_argument("--season", help="the season of this order; finalize takes the PO's own and refuses a different one")
    for sp in (d, c, f, r, rd):
        sp.add_argument("--brand-config", help="path to the brand .yaml (else $OC_BRAND_DIR, else oc/brands/)")
    args = p.parse_args(argv)
    if args.cmd == "read" and not (args.brand or args.brand_config):
        rd.error("give the brand: --brand-config <file.yaml> or --brand <name>")
    return args.fn(args)
