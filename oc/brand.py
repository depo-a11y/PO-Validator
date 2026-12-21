"""Brand config lookup, first hit wins:

1. --brand-config <path to a .yaml>
2. $OC_BRAND_DIR/<brand>.local.yaml, then $OC_BRAND_DIR/<brand>.yaml
3. oc/brands/<brand>.local.yaml (gitignored), then oc/brands/<brand>.yaml

The .local file holds commercial data (cost multiplier, history PO paths) and
must never be committed while the repo is public. example.yaml shows the shape.
Marais keeps the real ones in ~/Code/marais/_work/oc-brands/ (set OC_BRAND_DIR).

A config can also come without a file (the web page): `from_text` takes the
YAML itself, from an uploaded .yaml or a Streamlit secret, and `from_mapping`
takes a TOML table. All three paths apply the same DEFAULTS and REQUIRED keys,
and refuse a top-level key outside KEYS, naming it (a typo would be ignored).

Only a config read from a file (`load`) may name past POs by path. In a config
from text the history paths are never opened: anyone who can upload a config
could otherwise make the hosted app read any file on its server. `history` comes
back empty and `history_files` keeps each entry's label and bare file name, so
past POs uploaded on the page can still be matched to their season labels.

`source_kind` (optional text, e.g. "SAP demand export") says the file is not the brand's own order confirmation
and shows a WARN row naming it.

Which OCs a config accepts: `oc_supplier` names the issuer as printed and `oc_label` the
label, for an issuer with several (adidas AG: Y-3, Willy Chavarria, RS). Every reader
returns both per document and an OC that does not match the config is refused. fog needs
`oc_supplier` (one reader for FOG Essentials and Fear of God LLC); adidas, otb and thugclub
need `oc_label` (otb's is the collection's first word: MM or MM6; thugclub's is THUG CLUB or
a collaboration such as TC x AI); for admilano and ai the check runs when the key is set.
joor needs `oc_supplier`, the email domain of the brand
contact JOOR prints (the brand itself is a logo; joor reads no label). p3m (the "#3xxxxxx" ordering platform)
needs `oc_supplier`: its documents print the selling company and no separate label. richemont needs
`oc_supplier` (its Finance contact's email domain), `oc_label` (the maison printed before ORDER CONFIRMATION) and
`oc_customer` (Marais's Customer Number on them, in quotes): another retailer's has the same issuer and label.
`oc_style_prefix` (any
reader, checked when set): every OC line's style must start with one of them, so a brand sold
through an agency, whose issuer it shares with the agency's other brands, accepts only its own.

`adapter` picks the OC reader: a built-in reader for one known layout (`otb` Maison
Margiela/MM6, `admilano` AD Milano, `adidas` adidas AG, `fog` Fear of God, `thugclub` THUG CLUB
Corp. proforma invoices, `joor` the JOOR order print of any brand, `p3m` the "#3xxxxxx"
ordering platform: Willy Chavarria, Gosha Rubchinskiy, Maison MIHARA YASUHIRO, Amiri, `sportlux` the Palm
Angels distributor's order confirmations, `stoneisland` Sportswear Company S.p.A.'s Stone Island order
confirmations, and its ERP order export .xlsx, `richemont` Richemont's maisons: Azzedine Alaïa), `sheet` (an OC sent
as a spreadsheet, read by the config's `sheet:` column mapping; oc/adapters/sheet.py) or `ai` (any
layout, read by Claude; oc/adapters/ai.py). An `ai` brand must name `oc_supplier`
(the company printed as the issuer on its OCs) and `join_key`; a `sheet` brand `join_key` and `sheet:`.

`hold` (a sentence, off unless set) parks a config: every path that uses it (read, draft, complete, finalize)
refuses with that reason before reading or writing anything, e.g. until the store's codes and the OC's can be
joined. hold_row is the one check they share, so a held config fails closed everywhere.

`join_key` says how the store's manufacture_code is built from an OC line: a template
over {style}, {fabric}, {colour} and {colour_code}. The default, for otb, is
"{style}{fabric} {colour}" (e.g. S99ZZ0001P0001 101). {colour_code} looks the
OC's colour up in `colour_codes` (OC colour: store code, case-insensitive), for a brand
whose store code carries a short colour code where its OC prints the colour name.
The template is filled by plain substitution of exactly those four tokens, never by
str.format: a config can be an upload, and a format spec such as {style:>999999999}
would make the server build a huge string. Any other brace is refused at load.
title_tag and body_html are filled the same way, each from its own tokens (TEXT_TEMPLATES).

`match_ignore` (off unless set) is for a brand whose store codes and OC codes differ only in separators
("ZZ-0001 A1" printed, "ZZ0001 A1" live): characters such as "-_ " left out of both sides when an OC code
is matched to a live product (catalog.match), upper-cased. A MERGE row carries the live code; a NEW row the
OC's. Two live codes that become equal stop the draft, naming both. Letters and digits are refused.

`join_key_alt` (off unless set) is a second template, tried only for a line whose join_key code finds no live
product; it may also use {style_alt} (a sheet's style_alt column).
A line that carries no style_alt takes the style `export_styles` names for its printed style, so an OC that misprints
a style the store holds ('{style_alt} {colour}') merges into the live product under the store's code. When no live
product has either code, a NEW line is drafted under that code too, as long as it is the join_key's code over the
export style: the store's spelling follows the brand's export (draft.join_alt, amber, with the code the OC prints).

A config holds no season (Colwyn, 2026-11-16: "Colleague picks per run"). The colleague picks the season of each run
on the page (or `--season`), and `with_season` sets it on a copy of the config. A `season:` an old config still
carries is read and dropped, never used: a guessed season would re-season every re-bought live product on import.

`sku_prefix` is per season half: `S/S:` and `F/W:`, each the letters a new SKU starts with before the two digits of
the season picked (S/S: ZXSS makes ZXSS27001 in an S/S 27 run), or a MEN/WOMEN/UNISEX map of them for a brand
whose men's and women's SKUs differ. A product whose gender has no prefix of its own takes the default_gender's. Each
prefix ends in its half's season letters (S for S/S; F or W for F/W). A half with no prefix refuses that half's runs.
`sku_prefix_from` says, per season half, where that half's prefixes came from, as a sentence that starts "derived from
live, check" (from the brand's live SKUs) or says "not live, check" (kept from a hand-made PO, with no live SKUs of
that half to derive from). Every new SKU of that half is then amber under that mark, with the sentence in its Why and
in the draft's checks. A half with no sentence is a prefix the config sets by hand ("rule").

`subcategory_types` maps a linesheet's Subcategory, or an order export's Subcategory or Category (oc/orderexport.py),
to a Type without gender (the gender is put in front), a list of them (the first valid for the gender wins) or a full
Type; its keys are read in capitals. `export_styles` (off unless set) maps an OC style to the style the brand's order
exports print for it ('ZZ99A0001: ZZ99A00001'), so an export row one character off the OC joins; without it such a
near miss is a WARN and joins nothing. Each export style is named once.
It is also each such line's {style_alt}, for a join_key_alt that uses it (see join_key_alt).

`colour_vote_bar` (default 0.6) is the share of the live products a colour vote saw (resolve.Resolver._colour_votes:
a NEW product's colour words and colour family) that its winner needs, blank products counted against it. A brand
whose catalog names one colour code in many colours raises it (0.8: 8 of 10). It is above 0.5, or two colours each on
half the products would both pass and the catalog's order would pick, and at most 1; anything else is refused at load.

`title_style_number` (default false): every NEW title starts with its OC line's own style, whatever built the title,
and a number a sibling's title starts with is dropped (Stone Island: "Z900008 Short Parka in Black"; a live title
can carry a cut-off number, "Z90000 ..." for Z900009). `colour_name_from_oc` (default false): a NEW product's colour
name falls back to the OC line's own colour description when neither the catalog nor a cart names its colour code.
With title_style_number, a NEW title a live handle or another NEW product already has takes the first free number
after it ("<title> 2"), as the store names a same-named product. `colour_codes_confirmed_new` lists NEW manufacture
codes the buyer confirmed are a colour of their own though their colour code differs from a live product's of the same
style+fabric by its first letter only (Q9099 and R9099): the Checks WARN names them as decided.
`type_newest_season` (default false): when same-style siblings carry different Types, a NEW product takes the newest
season's and Checks says so; off, it takes the first sibling's, as before. `type_backed_only` (default false): a NEW
Type no sibling gives comes only from live products of the style family titled with the line's product class (80% of
them on one Type, and at least 3), the brand's product_class_types or the cart's Subcategory; never the family vote. Else it is blank. `title_spelling` maps a word of a NEW
title's stem, whole word and any case, to the house spelling ('Ss: SS', 'T-shirt: T-Shirt'), like colour_spelling.
Under type_backed_only a same-style product in another fabric gives its Type and title only when its title names the
line's product class, and siblings that disagree on Type leave it blank. `code_prefix` (a regular expression) is a
prefix a catalog code may carry that the order's does not (Stone Island's season, 'K2S15Z700005ZP005 ZC001'): siblings
and the ARCHIVED-product WARN read catalog codes without it.

Flagged rows (Colwyn, 2026-12-11: "if it is unsure, just get a human to write it, we just need a skeleton to go off"). A
line the tool cannot place with certainty is drafted as a FLAG row: its quantity, cost and sizes filled, its code as
printed or blank, the reason in the Flag column, amber, with a matching Review row. Finalize refuses every FLAG row
until a person rewrites it as NEW or MERGE. `placeholder_codes` (default TBU, TBC, TBA) are style codes a supplier
prints before a style has one: such a line is flagged with its code blank. `flag_lines` is a list of
`{code: <code>, reason: <text>}` or `{doc: <document number>, reason: <text>}`: every line whose code (its join_key or
join_key_alt code, or its printed style) or whose document is the one given is flagged with that reason. A line whose
colour the join_key needs a code for and `colour_codes` lacks is joined by join_key_alt when that code is live (an
exact code match: an amber MERGE); otherwise it is flagged, and with `colour_codes_live: true` the flag names the one
live product of the same style titled in the printed colour as a possible match (a guess is never merged). A line
with no colour, where the join_key needs a colour code, is flagged too. A FLAG row carries its OC line in the OC Line
column, so complete and reconcile meet the code a person writes there with the line's quantities and price.

For a brand whose store gives one printed colour a different code on some styles (BLACK is BK on most styles but BW
on black/white sneakers), `colour_codes_by_style` maps an OC style to
its own `OC colour: store code` lines, tried before colour_codes, so a re-bought style joins its live code (a divergent
code is a translation, never a correction). `colour_codes_unsure` lists `{style: <glob>, colours: [..]}`, the glob over
the style as the store keys it (`*` any run, `?` one character, nothing else special: "???FW*"): a line whose style
matches and whose colour is listed, and which colour_codes_by_style does not cover, gets no code
from colour_codes and is placed as a colour colour_codes lacks (join_key_alt, else a FLAG row for a person), because
that colour's code on a new style of that kind is the buyer's call.

For a brand whose colour codes are per style (Represent: Black is 01 on one style, 001 on another), so a colour_codes
line is a guess: `duplicate_guard` (default false) flags a line whose code is not live while a live product of its
style is titled in the colour it prints, naming that product (it would be a NEW duplicate of it); and
`colour_name_printed` (default false) titles a NEW product in the colour the order prints, never in a name the catalog
gives the guessed code. Both are off unless a config names them.
"""
import collections
import copy
import fnmatch
import os
import re
from collections.abc import Mapping
from pathlib import Path

import yaml

from .util import cost_currency, norm_code, norm_size

BRANDS = Path(__file__).resolve().parent / "brands"

DEFAULTS = dict(
    status="Active", published_new=False, published_merge=True, new_sale="NEW",
    option1_name="Colour", option2_name="Size", sku_digits=3,
    title_tag="{vendor} - {title} |MARAIS",
    body_html="<p>Composition: {composition}</p> <p>Made in {made_in}</p> <p>SKU: {code}</p>",
    unknown="-", womens_prefix="Womens ", history=[], product_class_types={},
    colour_families={}, default_gender="MEN", country_names={},
    colour_vote_bar=0.6,
    title_style_number=False, colour_name_from_oc=False, colour_name_printed=False, duplicate_guard=False, type_newest_season=False, type_backed_only=False,
    placeholder_codes=["TBU", "TBC", "TBA"], flag_lines=[], colour_codes_live=False,
)

REQUIRED = ["vendor", "adapter", "sku_prefix", "cost_multiplier",
            "cost_currency", "margin_floor"]

OPTIONAL = ["oc_supplier", "oc_label", "oc_style_prefix", "join_key", "join_key_alt", "match_ignore", "size_map",
            "colour_codes", "colour_spelling", "heel_codes", "subcategory_types", "title_prefixes", "sheet",
            "source_kind", "hold", "price_round"]   # price_round: retired 2026-11-12, still in old configs, dropped
OPTIONAL += ["colour_codes_confirmed_new", "title_spelling", "code_prefix"]   # NEW codes the buyer confirmed are not a live colour under another code
OPTIONAL += ["size_scale"]   # a second size scale printed on some lines (EU thirds), mapped per order gender
OPTIONAL += ["oc_customer"]   # richemont: the retailer's Customer Number its confirmations must print
OPTIONAL += ["sku_prefix_from", "season"]   # season: picked per run since 2026-11-16; an old config's is dropped
OPTIONAL += ["colour_codes_by_style", "colour_codes_unsure"]   # per-style colour codes; colours left to a person
OPTIONAL += ["bare_dollar"]   # the one currency a bare "$" on this brand's OCs means (never global)
OPTIONAL += ["export_styles"]   # OC style: the style the brand's order exports print for it (oc/orderexport.py)

KEYS = set(DEFAULTS) | set(REQUIRED) | set(OPTIONAL)

# built-in readers, one per known layout (oc/adapters/<name>.py)
FIXED = ("otb", "admilano", "adidas", "fog", "thugclub", "joor", "p3m", "sportlux", "stoneisland")
FIXED += ("richemont",)   # Richemont's maisons (Azzedine Alaïa)
FIXED += ("sheet",)   # built-in too: a spreadsheet OC of any layout, read by the brand config's sheet: mapping
ADAPTERS = FIXED + ("ai",)
GLOB = re.compile(r"[A-Za-z0-9 ._/*?-]+")   # colour_codes_unsure style: fnmatch's * and ?, never [ ] or a regex
JOIN_FIELDS = ("style", "fabric", "colour", "colour_code")
JOIN_TOKEN = re.compile(r"\{(style|fabric|colour|colour_code)\}")
ALT_TOKEN = re.compile(r"\{(style|style_alt|fabric|colour|colour_code)\}")   # join_key_alt may also use {style_alt}
DEFAULT_JOIN_KEY = "{style}{fabric} {colour}"
AI_NEEDS = {
    "oc_supplier": "oc_supplier: the company name printed as the issuer on this brand's order confirmations "
                   "(a list if it varies), so a PDF from another supplier is refused",
    "join_key": "join_key: how the store's manufacture_code is built from an OC line, from {style}, {fabric}, "
                "{colour} and {colour_code}, e.g. \"{style} {colour_code}\" (with colour_codes mapping each OC "
                "colour to its store code, e.g. GREY: GR)",
}


# Fixed readers that serve several brands: the config must say which one it accepts.
FIXED_NEEDS = {
    "otb": {"oc_label": "oc_label: the first word of this brand's OC collections (MM for Maison Margiela, MM6 for "
                        "MM6); one OTB reader serves both, so the config says which it accepts"},
    "fog": {"oc_supplier": "oc_supplier: the issuer printed on this brand's OCs (FOG Essentials or Fear of God LLC); "
                           "one reader serves both, so the config says which it accepts"},
    "adidas": {"oc_label": "oc_label: the label printed at the start of this brand's line descriptions (Y-3, "
                           "Willy Chavarria or RS); one adidas AG reader serves all three"},
    "sheet": {"join_key": "join_key: how the store's manufacture_code is built from a sheet line, e.g. \"{style} "
                          "{colour}\" ({colour} is the sheet's colour_code column when it is mapped)"},
    "thugclub": {"oc_label": "oc_label: THUG CLUB for the house line, and a collaboration's label as printed at the "
                             "start of its product names (TC x AI for Thug Club x Alpha Industries) to accept that "
                             "too; one THUG CLUB Corp. reader serves both"},
    "joor": {"oc_supplier": "oc_supplier: the email domain of the Brand Information contact on this brand's JOOR "
                            "orders (e.g. brand.com; a list if it varies; an agency's for an agency order); one JOOR "
                            "reader serves every brand on JOOR, which prints the brand only as a logo"},
    "p3m": {"oc_supplier": "oc_supplier: the company printed at the top left of this brand's order confirmations, "
                           "beside 'Order number #3...' (e.g. SOSU CO.,LTD. for Maison MIHARA YASUHIRO); one reader "
                           "serves every brand on that ordering platform"},
    "stoneisland": {"oc_label": "oc_label: the label printed under 'Collection' on this brand's order confirmations "
                                "(STONE ISLAND); Sportswear Company S.p.A. issues them for more than one line"},
    "sportlux": {"oc_supplier": "oc_supplier: the issuer printed at the top of this brand's OCs (Sportlux General "
                                "Trading FZCO); its OCs print no label, so the issuer is what holds the config to them"},
    "richemont": {"oc_supplier": "oc_supplier: the email domain of the Finance contact on this brand's order "
                                 "confirmations (richemont.com)",
                  "oc_label": "oc_label: the maison printed before ORDER CONFIRMATION (e.g. AZZEDINE ALAÏA SAS); one "
                              "reader serves every Richemont maison",
                  "oc_customer": "oc_customer: Marais's Customer Number printed on them, in quotes (\"990001\"), so a "
                                 "confirmation the maison sent another retailer is refused"},
}


HOLD_CHECK = "Brand config is not on hold"



def _size_scale(v, source):
    """size_scale: {when: [marks], MEN: {printed: store}, WOMEN: {...}}. A line printing any size that holds one of
    the marks takes its order gender's map for every size it prints (MM6's thirds-scale sneakers: 37⅓ -> 6); a line
    without one keeps its printed names (MM6's whole-EU sneakers stay 36-46). None when the config has none."""
    if not v:
        return None
    bad = (f"{source}: size_scale is 'when: [marks]' (the printed text that says a line is on this scale, e.g. ⅓) and "
           f"one 'printed size: store size' table per gender ({', '.join(GENDERS)}), got {v!r}")
    if not isinstance(v, Mapping) or not set(v) - {"when"} or not set(v) <= {"when", *GENDERS}:
        raise BrandError(bad)
    when = v.get("when")
    if not isinstance(when, list) or not when or not all(isinstance(w, str) and w.strip() for w in when):
        raise BrandError(bad)
    maps = {}
    for g in set(v) - {"when"}:
        m = v[g]
        if not isinstance(m, Mapping) or not m or not all(isinstance(x, (str, int, float)) and not isinstance(x, bool)
                                                          and str(x).strip() for kv in m.items() for x in kv):
            raise BrandError(bad)
        maps[g] = {norm_size(k): norm_size(x) for k, x in m.items()}
    return dict(when=[w.strip() for w in when], maps=maps)

def hold_row(cfg):
    """The FAIL row naming the reason when the config is on hold (`hold`), else None."""
    hold = (cfg or {}).get("hold")
    return dict(Check=HOLD_CHECK, Result="FAIL", Detail=f"This brand's config is on hold: {hold}") if hold else None


class BrandError(Exception):
    pass


class ColourCodeError(Exception):
    def __init__(self, colours):
        self.colours = colours
        super().__init__(
            f"{len(colours)} OC colour(s) have no code in the brand config's colour_codes: {', '.join(colours)}. "
            "Add each to colour_codes as 'OC colour: store code' (e.g. GREY: GR) and build again.")


# ---- the season of a run, and the SKU prefix it gives ------------------------------------------------------------
SEASON = re.compile(r"(S/S|F/W) (\d{2})")   # the store's own spelling of custom.product_season: S/S 27, F/W 26
LOOSE_SEASON = re.compile(r"\b(S/S|F/W|A/W)\s*(\d{2})\b")
GENDERS = ("MEN", "WOMEN", "UNISEX")
HALF_LETTERS = {"S/S": ("S",), "F/W": ("F", "W")}   # the season letters a half's SKU prefix ends in
DERIVED = "derived from live, check"   # the source of a new SKU whose prefix the config says was derived from live
NOT_LIVE = "not live, check"   # the source of a new SKU whose prefix no live SKU of its half shows (kept from a hand PO)
PREFIX_SHAPE = ("sku_prefix is a prefix per season half, each the letters of a new SKU before the season's two "
                "digits, on lines of their own: 'S/S: ZXSS' and 'F/W: ZXFW' (the draft adds the digits of the season "
                "picked for the run), or a MEN/WOMEN/UNISEX map of them where the brand's men's and women's SKUs "
                "differ")


COST_CHECK = "Cost multiplier for the season"


def _rate(v):
    return not isinstance(v, bool) and isinstance(v, (int, float)) and 0 < v < 20


def _cost_map(v, source):
    """cost_multiplier is a number above 0 and below 20, or a map of the store's season spelling to one, or to a map
    of selling session to one (MM6: {S/S 27: {SHOW: 1.7, AVP: 1.75}})."""
    if _rate(v):
        return
    ok = isinstance(v, Mapping) and v and all(
        isinstance(s, str) and SEASON.fullmatch(s) and (_rate(m) or isinstance(m, Mapping) and m and all(
            isinstance(k, str) and k.strip() and _rate(x) for k, x in m.items())) for s, m in v.items())
    if not ok:
        raise BrandError(f"{source}: cost_multiplier is a number above 0 and below 20, or a map of season to one "
                         f"({{S/S 27: 1.37, F/W 26: 1.33}}), or of season to a map of selling session to one "
                         f"({{S/S 27: {{SHOW: 1.7, AVP: 1.75}}}}), got {v!r}")


def season_cost(cfg):
    """(the run's season's multiplier: a number, or a map of selling session to one; None) or (None, why the run
    holds). A plain number is every season's; a season the map does not list holds."""
    v = cfg["cost_multiplier"]
    if not isinstance(v, Mapping):
        return v, None
    season = cfg.get("season")
    m = v.get(season)
    if m is None:
        return None, (f"the brand config's cost_multiplier lists {', '.join(v)}, not {season}: add the multiplier "
                      f"{season} is costed at (Colwyn 2026-12-18: one per season in the file)")
    return m, None


def _words(text):
    return {w for w in re.split(r"[^0-9A-Z]+", str(text or "").upper()) if w}


def costed(cfg, docs=None, priced=None):
    """(the run's config with its season's cost_multiplier as a number, None), or (None, why the run holds). A season
    costed per selling session takes its session from the order, never a file name (the server reads <drive id>.pdf
    and ready-<id>-<sha>.xlsx): at draft from `docs`, the session word each confirmation's Collection prints, one
    and the same in all of them (MM6: 'MM6 RTW SHOW'); at finalize from `priced`, the PO's (wholesale, Variant Cost)
    pairs, the one session rate that reproduces every cost. Anything else holds."""
    if not isinstance(cfg["cost_multiplier"], Mapping):
        return cfg, None
    m, problem = season_cost(cfg)
    if problem:
        return None, problem
    if not isinstance(m, Mapping):
        return dict(cfg, cost_multiplier=m), None
    season, said = cfg.get("season"), ", ".join(f"{k} {x}" for k, x in m.items())
    if priced is not None:
        pairs = [(w, c) for w, c in priced if w is not None and c is not None]
        fits = [k for k, x in m.items() if pairs and all(abs(round(w * x, 2) - c) <= 0.005 for w, c in pairs)]
        if len(fits) != 1:
            return None, (f"{season} is costed per selling session ({said}) and the PO's Variant Costs must all be "
                          f"Wholesale Price x one of them: {len(pairs)} costed rows fit "
                          f"{' and '.join(fits) if fits else 'none'}. Put back the costs the draft wrote")
        return dict(cfg, cost_multiplier=m[fits[0]], cost_session=fits[0]), None
    per = [(d.get("doc"), d.get("collection"), [k for k in m if k.strip().upper() in _words(d.get("collection"))])
           for d in docs or []]
    keys = {h[0] for _, _, h in per if len(h) == 1}
    if not per or any(len(h) != 1 for _, _, h in per) or len(keys) != 1:
        seen = "; ".join(f"{doc} prints {coll!r}" + (f" ({' and '.join(h)})" if h else "") for doc, coll, h in per)
        return None, (f"{season} is costed per selling session ({said}) and every confirmation's Collection must "
                      f"print the same one of {', '.join(m)} as a word: " + (seen or "there is no confirmation"))
    key = keys.pop()
    return dict(cfg, cost_multiplier=m[key], cost_session=key), None


def session_note(cfg):
    """The INFO detail for a run costed per selling session, else None."""
    if not cfg.get("cost_session"):
        return None
    return (f"{cfg['season']} {cfg['cost_session']}: Variant Cost = Wholesale Price x {cfg['cost_multiplier']}, the "
            f"session read from the order itself")


def with_season(cfg, season):
    """A copy of the config for one run, with the season the colleague picked, in the store's spelling."""
    s = str(season if season is not None else "").strip()
    if not SEASON.fullmatch(s):
        raise BrandError(f"the season of a run is written as the store writes it, S/S 27 or F/W 26, got {season!r}")
    return dict(cfg, season=s)


def season_order(season):
    """(year, 0 for S/S or 1 for F/W and A/W) to sort seasons by, from any spelling the store holds; None for none."""
    m = LOOSE_SEASON.search(str(season or "").upper())
    return (int(m.group(2)), 0 if m.group(1) == "S/S" else 1) if m else None


def prefix_gender(cfg, gender=None):
    """The gender whose prefix a product of `gender` takes in the run's season: its own, else the default_gender's;
    None when the season's half has one prefix for every gender, or none."""
    pre = (cfg.get("sku_prefix") or {}).get(SEASON.fullmatch(cfg["season"]).group(1))
    if not isinstance(pre, Mapping):
        return None
    return gender if gender in pre else cfg["default_gender"]


def sku_prefix(cfg, gender=None):
    """(prefix, why) for a new SKU of a product of `gender` in the run's season: the config's prefix for the season's
    half (the default_gender's when the gender has none of its own) and the season's two digits. (None, why) when
    the config has no prefix for that half."""
    half, yy = SEASON.fullmatch(cfg["season"]).groups()
    pre = (cfg.get("sku_prefix") or {}).get(half)
    if pre is None:
        return None, f"the brand config has no SKU prefix for {half} seasons"
    g = prefix_gender(cfg, gender)
    if g is None:
        return pre + yy, f"the {half} prefix"
    why = "" if g == gender else f"; no {gender or 'gender'} prefix, so the {g} one (default_gender)"
    return pre[g] + yy, f"the {g} {half} prefix" + why


def prefix_mark(cfg):
    """(source, sentence) of the run's new SKUs, by sku_prefix_from for the season's half: (DERIVED, ...) or
    (NOT_LIVE, ...), else ("rule", None) for a prefix the config sets by hand."""
    note = (cfg.get("sku_prefix_from") or {}).get(SEASON.fullmatch(cfg["season"]).group(1))
    if note is None:
        return "rule", None
    return (DERIVED if note.startswith(DERIVED) else NOT_LIVE), note


def prefix_summary(cfg):
    """'ZXMS27 (MEN), ZXWS27 (WOMEN)' or 'ZXSS27': the prefixes new SKUs of the run take; None for no prefix."""
    pre = (cfg.get("sku_prefix") or {}).get(SEASON.fullmatch(cfg["season"]).group(1))
    if pre is None or not isinstance(pre, Mapping):
        return sku_prefix(cfg)[0]
    return ", ".join(f"{sku_prefix(cfg, g)[0]} ({g})" for g in GENDERS if g in pre)


def _sku_prefix(cfg, source):
    """sku_prefix checked at load (PREFIX_SHAPE). A one-string prefix ('ZXSS27') is refused: it holds one season, so
    it could not follow the season picked for a run. A prefix is 1 to 12 capital letters and digits (an upload cannot
    build a huge SKU) ending in its half's season letters, so an S/S run never writes F/W letters."""
    pre = cfg["sku_prefix"]
    if not isinstance(pre, Mapping) or not pre or any(k not in HALF_LETTERS for k in pre):
        raise BrandError(f"{source}: {PREFIX_SHAPE}; got {pre!r}")
    out = {}
    for half, v in pre.items():
        if isinstance(v, Mapping):
            if not v or any(g not in GENDERS for g in v):
                raise BrandError(f"{source}: sku_prefix {half} by gender names MEN, WOMEN or UNISEX, got {v!r}")
            if cfg["default_gender"] not in v:
                raise BrandError(f"{source}: sku_prefix {half} by gender must name the default_gender "
                                 f"({cfg['default_gender']}), whose prefix a product of another gender takes; "
                                 f"got {v!r}")
            v = dict(v)
        for p in (v.values() if isinstance(v, dict) else [v]):
            if not isinstance(p, str) or not re.fullmatch(r"[A-Z0-9]{1,12}", p):
                raise BrandError(f"{source}: sku_prefix {half} is 1 to 12 capital letters and digits, got {p!r}")
            if not p.endswith(HALF_LETTERS[half]):
                raise BrandError(f"{source}: sku_prefix {half} {p!r} must end in its season letters "
                                 f"({' or '.join(HALF_LETTERS[half])}), so a {half} run never writes another half's")
        out[half] = v
    cfg["sku_prefix"] = out
    notes = cfg.get("sku_prefix_from")
    if notes is None:
        return
    if not isinstance(notes, Mapping) or not notes or any(h not in out for h in notes):
        raise BrandError(f"{source}: sku_prefix_from says, per season half that has a prefix (S/S:, F/W:), where that "
                         f"half's prefixes came from; got {notes!r}")
    for half, note in notes.items():
        if not isinstance(note, str) or not (note.startswith(DERIVED) or NOT_LIVE in note):
            raise BrandError(f"{source}: sku_prefix_from {half} is a sentence that starts \"{DERIVED}\" or says "
                             f"\"{NOT_LIVE}\", got {note!r}")
    cfg["sku_prefix_from"] = dict(notes)


def norm_colour(colour):
    return " ".join(str(colour or "").split()).upper()


def join_fields(template):
    return JOIN_TOKEN.findall(template)


TEXT_TEMPLATES = {"title_tag": ("vendor", "title"), "body_html": ("composition", "made_in", "code")}


def _tokens(fields):
    return re.compile(r"\{(" + "|".join(fields) + r")\}")


def fill_text(brand, key, **values):
    """The brand's title_tag or body_html with exactly its own tokens replaced; any other text is copied as is."""
    return _tokens(TEXT_TEMPLATES[key]).sub(lambda m: str(values[m.group(1)]), brand[key])


def code_for(brand, style, fabric, colour, tpl=None, style_alt=None):
    """The store's manufacture_code for an OC line, by the brand's join_key (or the template given, e.g.
    join_key_alt). None when the template needs a {style_alt} the line does not carry."""
    tpl = tpl or (brand or {}).get("join_key") or DEFAULT_JOIN_KEY
    if "{style_alt}" in tpl and not style_alt:
        return None
    vals = dict(style=style, fabric=fabric or "", colour=colour or "", style_alt=style_alt or "")
    if "colour_code" in ALT_TOKEN.findall(tpl):
        cc = colour_code_of(brand, style, colour)
        if cc is None:
            raise ColourCodeError([str(colour)])
        vals["colour_code"] = cc
    return norm_code(ALT_TOKEN.sub(lambda m: str(vals[m.group(1)]), tpl))


def unsure(brand, style, colour):
    """True when a colour_codes_unsure pattern matches this style and lists this colour (colour_code_of tries the
    style's own colour_codes_by_style line first)."""
    c, s = norm_colour(colour), norm_code(style or "")
    return any(c in r["colours"] and fnmatch.fnmatchcase(s, r["style"]) for r in (brand or {}).get("colour_codes_unsure") or ())


def colour_code_of(brand, style, colour):
    """The store's colour code for an OC line's colour: colour_codes_by_style for its style, else None when
    colour_codes_unsure leaves it to a person, else colour_codes; None when none gives one."""
    c, s = norm_colour(colour), norm_code(style or "")
    own = ((brand or {}).get("colour_codes_by_style") or {}).get(s, {})
    if c in own:
        return own[c]
    if unsure(brand, style, colour):
        return None
    return ((brand or {}).get("colour_codes") or {}).get(c)


def code_or_none(brand, style, fabric, colour, tpl=None, style_alt=None):
    """code_for, or None when the template needs a colour code colour_codes lacks (the line is then flagged)."""
    try:
        return code_for(brand, style, fabric, colour, tpl, style_alt)
    except ColourCodeError:
        return None


def flag_reason(brand, line, codes):
    """The reason the brand's flag_lines gives a line (its document, or one of `codes`/its printed style), else None."""
    for f in (brand or {}).get("flag_lines") or []:
        if "doc" in f and str(line.get("doc")) == f["doc"]:
            return f["reason"]
        if "code" in f and f["code"] in {norm_code(c) for c in list(codes) + [line.get("style")] if c}:
            return f["reason"]
    return None


def is_placeholder(brand, style):
    """True for a printed style code that is a supplier's placeholder (placeholder_codes: TBU, TBC, TBA)."""
    return norm_code(style) in {norm_code(c) for c in (brand or {}).get("placeholder_codes",
                                                                         DEFAULTS["placeholder_codes"]) or ()}


def find(name, config_path=None):
    if config_path:
        p = Path(os.path.expanduser(config_path))
        if not p.exists():
            raise BrandError(f"--brand-config {p} does not exist")
        return p
    dirs = _dirs()
    for d in dirs:
        for cand in (d / f"{name}.local.yaml", d / f"{name}.yaml"):
            if cand.exists():
                return cand
    raise BrandError(f"no brand config for '{name}' in {', '.join(map(str, dirs))} "
                     f"(copy oc/brands/example.yaml to {name}.local.yaml there, or pass --brand-config)")


def _dirs():
    dirs = [Path(os.path.expanduser(os.environ["OC_BRAND_DIR"]))] if os.environ.get("OC_BRAND_DIR") else []
    dirs.append(BRANDS)
    return dirs


def local_configs():
    """{brand name: path} for every config `find` would reach, first hit wins. example.yaml is skipped."""
    out = {}
    for d in _dirs():
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.yaml")):
            name = p.name[:-len(".local.yaml")] if p.name.endswith(".local.yaml") else p.stem
            if name != "example" and name not in out:
                out[name] = find(name)
    return out


class _OneKeyLoader(yaml.SafeLoader):
    """safe_load that refuses a mapping naming one key twice: YAML keeps the last silently, so a config line is lost."""


def _one_key_mapping(loader, node, deep=False):
    loader.flatten_mapping(node)
    seen = set()
    for k, _ in node.value:
        key = loader.construct_object(k, deep=deep)
        try:
            dup = key in seen
            seen.add(key)
        except TypeError:
            continue
        if dup:
            raise yaml.constructor.ConstructorError(None, None, f"key {key!r} is given twice in one mapping (YAML "
                                                    "would keep only the last)", k.start_mark)
    return loader.construct_mapping(node, deep=deep)


_OneKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _one_key_mapping)


def _parse(text, source):
    try:
        return yaml.load(text, Loader=_OneKeyLoader)
    except yaml.YAMLError as e:
        raise BrandError(f"{source}: not valid YAML ({e})") from None


def load(name_or_path, config_path=None):
    p = Path(name_or_path)
    if config_path or not p.suffix:
        p = find(name_or_path, config_path)
    return _finish(_parse(p.read_text(), str(p)), str(p), p.name.split(".")[0], paths=True)


def from_text(text, source, name=None):
    """A config from YAML text (an uploaded .yaml or a secret). `source` is shown in place of a path."""
    return _finish(_parse(text, source), source, name)


def from_mapping(data, source, name=None):
    """A config from a mapping, e.g. a TOML table in Streamlit secrets."""
    return _finish(_plain(data), source, name)


def _reader_keys(cfg, data, source):
    """adapter, oc_supplier, join_key and colour_codes, checked at load so a bad config never reaches a PDF."""
    hold = cfg.get("hold")
    if hold is not None and (not isinstance(hold, str) or not hold.strip()):
        raise BrandError(f"{source}: hold is the reason this brand's config must not be used yet, as a sentence "
                         f"(the page refuses every OC for the brand while it is set), got {hold!r}")
    if cfg["adapter"] not in ADAPTERS:
        raise BrandError(f"{source}: adapter must be one of {', '.join(ADAPTERS)}, got {cfg['adapter']!r}")
    if cfg["adapter"] == "ai":
        need = [k for k in AI_NEEDS if not data.get(k)]
        if need:
            raise BrandError(f"{source}: adapter: ai needs {' and '.join(need)}. Add "
                             + "; ".join(AI_NEEDS[k] for k in need) + ".")
    need = [k for k in FIXED_NEEDS.get(cfg["adapter"], {}) if not data.get(k)]
    if need:
        raise BrandError(f"{source}: adapter: {cfg['adapter']} needs {' and '.join(need)}. Add "
                         + "; ".join(FIXED_NEEDS[cfg["adapter"]][k] for k in need) + ".")
    ign = cfg.get("match_ignore")
    if ign is not None and (not isinstance(ign, str) or not ign or any(ch.isalnum() for ch in ign)):
        raise BrandError(f"{source}: match_ignore is the separator characters (no letters or digits) left out of "
                         f"both codes when matching the OC to live products, e.g. \"-_ \", got {ign!r}")
    for key, what in (("oc_supplier", "a company name"), ("oc_label", "a label name"),
                      ("oc_style_prefix", "a style-number prefix")):
        val = cfg.get(key)
        if val:
            val = [val] if isinstance(val, str) else list(val)
            if not all(isinstance(x, str) and x.strip() for x in val):
                raise BrandError(f"{source}: {key} is {what} or a list of them, got {cfg[key]!r}")
            cfg[key] = val
    cust = cfg.get("oc_customer")
    if cust is not None:
        cust = list(cust) if isinstance(cust, (list, tuple)) else [cust]
        if not cust or not all(isinstance(x, str) and x.strip() for x in cust):
            raise BrandError(f"{source}: oc_customer is a customer number in quotes (\"990001\") or a list of them, "
                             f"got {cfg['oc_customer']!r}")
        cfg["oc_customer"] = [x.strip() for x in cust]
    kind = cfg.get("source_kind")
    if kind is not None and not (isinstance(kind, str) and kind.strip()):
        raise BrandError(f"{source}: source_kind is a short text naming what the file is "
                         f"(e.g. 'SAP demand export'), got {kind!r}")
    tpl = cfg.get("join_key") or DEFAULT_JOIN_KEY
    if not isinstance(tpl, str):
        raise BrandError(f"{source}: join_key is a text template, got {tpl!r}")
    fields, rest = join_fields(tpl), JOIN_TOKEN.sub("", tpl)
    if "{" in rest or "}" in rest or not fields:
        bad = re.findall(r"\{[^{}]*\}?", rest)
        raise BrandError(f"{source}: join_key {tpl!r} may use only " + ", ".join("{" + f + "}" for f in JOIN_FIELDS)
                         + ", each written exactly so (no format specs, conversions or other braces)"
                         + (f"; not allowed: {', '.join(bad)}" if bad else ""))
    cfg["join_key"] = tpl
    alt = cfg.get("join_key_alt")
    if alt is not None:
        rest = ALT_TOKEN.sub("", alt) if isinstance(alt, str) else "{"
        if "{" in rest or "}" in rest or not ALT_TOKEN.findall(alt) or alt == tpl:
            raise BrandError(f"{source}: join_key_alt is a second join template, tried only when join_key finds no "
                             "live product, from {style}, {style_alt}, {fabric}, {colour}, {colour_code}, and not "
                             f"join_key itself; got {alt!r}")
        fields = fields + ALT_TOKEN.findall(alt)
    codes = cfg.get("colour_codes") or {}
    if not isinstance(codes, Mapping):
        raise BrandError(f"{source}: colour_codes is a list of 'OC colour: store code' lines, got {codes!r}")
    if "colour_code" in fields and not codes:
        raise BrandError(f"{source}: join_key uses {{colour_code}} but there is no colour_codes table "
                         "(OC colour: store code, e.g. GREY: GR)")
    cfg["colour_codes"] = {norm_colour(k): str(v).strip() for k, v in codes.items()}
    _style_colours(cfg, fields, source)
    bare = cfg.get("bare_dollar")
    if bare is not None and (not isinstance(bare, str) or bare.strip().upper() != cost_currency(cfg)):
        raise BrandError(f"{source}: bare_dollar names the currency a bare '$' on this brand's OCs is in, and it must be "
                         f"the brand's cost_currency ({cost_currency(cfg)}), got {bare!r}")
    if bare is not None:
        cfg["bare_dollar"] = bare.strip().upper()
    sizes = cfg.get("size_map") or {}
    if not isinstance(sizes, Mapping) or not all(isinstance(x, (str, int)) and not isinstance(x, bool) and str(x).strip()
                                                 for kv in sizes.items() for x in kv):
        raise BrandError(f"{source}: size_map is a list of 'printed size: store size' lines, each a word or number "
                         f"(e.g. 31x34: 31), got {sizes!r}")
    cfg["size_map"] = {norm_size(k): norm_size(v) for k, v in sizes.items()}
    cfg["size_scale"] = _size_scale(cfg.get("size_scale"), source)
    if cfg["adapter"] == "sheet":
        from .adapters import sheet
        bad = sheet.check_mapping(cfg.get("sheet"), cfg)
        if bad:
            raise BrandError(f"{source}: " + "; ".join(bad))


def _style_colours(cfg, fields, source):
    """colour_codes_by_style ({OC style: {OC colour: store code}}) and colour_codes_unsure ([{style: <glob, * and ?
    only>, colours: [..]}]), checked and normalised at load; either one binds only a join_key or join_key_alt that uses {colour_code}."""
    by, uns = cfg.get("colour_codes_by_style"), cfg.get("colour_codes_unsure")
    if (by is not None or uns is not None) and "colour_code" not in fields:
        raise BrandError(f"{source}: colour_codes_by_style and colour_codes_unsure work on {{colour_code}}, which "
                         "neither join_key nor join_key_alt uses")
    if by is not None:
        if not isinstance(by, Mapping) or not all(
                isinstance(st, (str, int)) and not isinstance(st, bool) and str(st).strip() and isinstance(m, Mapping)
                and m and all(isinstance(k, (str, int)) and not isinstance(k, bool) and str(k).strip()
                              and isinstance(v, (str, int)) and not isinstance(v, bool) and str(v).strip()
                              for k, v in m.items()) for st, m in by.items()):
            raise BrandError(f"{source}: colour_codes_by_style maps an OC style to its own 'OC colour: store code' "
                             f"lines (ZZ0001: {{BLACK: BW}}), got {by!r}")
        cfg["colour_codes_by_style"] = {norm_code(str(st)): {norm_colour(k): str(v).strip() for k, v in m.items()}
                                        for st, m in by.items()}
    if uns is not None:
        bad = (f"{source}: colour_codes_unsure is a list of {{style: <glob: letters, digits, * and ?>, colours: "
               f"[<OC colour>, ..]}} "
               f"(a new style's code for those colours is left to a person), got {uns!r}")
        if not isinstance(uns, list) or not uns:
            raise BrandError(bad)
        out = []
        for r in uns:
            if not isinstance(r, Mapping) or set(r) != {"style", "colours"} or not isinstance(r["style"], str) \
                    or not r["style"].strip() or len(r["style"]) > 200 or not isinstance(r["colours"], list) \
                    or not r["colours"] or not all(isinstance(c, str) and c.strip() for c in r["colours"]):
                raise BrandError(bad)
            if not GLOB.fullmatch(r["style"].strip()):
                raise BrandError(f"{source}: colour_codes_unsure style {r['style']!r} is a glob of letters, digits, "
                                 "'-', '.', '/', '_', spaces, '*' (any run) and '?' (one character); no other "
                                 "pattern characters (a config can be an upload, so it never carries a regular "
                                 "expression)")
            out.append({"style": norm_code(r["style"]), "colours": [norm_colour(c) for c in r["colours"]]})
        cfg["colour_codes_unsure"] = out


def _numbers(cfg, source):
    """Numbers from a config, which can be an upload: checked so none can blow up memory or time. sku_digits is a
    format width (a huge one builds a huge string); the money rates must be ordinary positive numbers, and the colour
    vote bar a share above a half."""
    digits = cfg.get("sku_digits")
    if isinstance(digits, bool) or not isinstance(digits, int) or not 1 <= digits <= 12:
        raise BrandError(f"{source}: sku_digits is how many digits follow the SKU prefix, a whole number from 1 to "
                         f"12, got {digits!r}")
    v = cfg.get("margin_floor")
    if not _rate(v):
        raise BrandError(f"{source}: margin_floor is a number above 0 and below 20, got {v!r}")
    _cost_map(cfg.get("cost_multiplier"), source)
    bar = cfg.get("colour_vote_bar")
    if isinstance(bar, bool) or not isinstance(bar, (int, float)) or not 0.5 < bar <= 1:
        raise BrandError(f"{source}: colour_vote_bar is the share of the live products a colour vote saw that its "
                         f"winner needs, a number above 0.5 and at most 1 (0.8 is 80%), got {bar!r}")
    done = cfg.get("colour_codes_confirmed_new")
    if done is not None and (not isinstance(done, list) or not all(isinstance(c, str) and c.strip() for c in done)):
        raise BrandError(f"{source}: colour_codes_confirmed_new is a list of manufacture codes, got {done!r}")
    pre = cfg.get("code_prefix")
    if pre is not None:
        try:
            re.compile(pre)
        except (re.error, TypeError) as e:
            raise BrandError(f"{source}: code_prefix is a regular expression, got {pre!r}: {e}") from None
    spell = cfg.get("title_spelling")
    if spell is not None and (not isinstance(spell, Mapping) or not all(
            isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip() for k, v in spell.items())):
        raise BrandError(f"{source}: title_spelling maps a title word to its house spelling ('Ss: SS'), got {spell!r}")
    _flags(cfg, source)
    for key in ("title_style_number", "colour_name_from_oc", "type_newest_season", "type_backed_only",
                "colour_codes_live", "colour_name_printed", "duplicate_guard"):
        if not isinstance(cfg.get(key), bool):
            raise BrandError(f"{source}: {key} is true or false, got {cfg.get(key)!r}")
    cfg.pop("price_round", None)   # retail is never fitted or rounded since 2026-11-12; an old config's key is unused


def _flags(cfg, source):
    """placeholder_codes (a list of style codes) and flag_lines (a list of {code or doc, reason}), checked at load."""
    ph = cfg.get("placeholder_codes")
    if not isinstance(ph, list) or not all(isinstance(c, str) and c.strip() for c in ph):
        raise BrandError(f"{source}: placeholder_codes is a list of style codes a supplier prints before a style has "
                         f"one (TBU, TBC, TBA), got {ph!r}")
    cfg["placeholder_codes"] = [norm_code(c) for c in ph]
    fl = cfg.get("flag_lines")
    bad = (f"{source}: flag_lines is a list of lines for a person to write, each 'code: <code>' or 'doc: <document "
           f"number>' with 'reason: <text>', got {fl!r}")
    if not isinstance(fl, list):
        raise BrandError(bad)
    out = []
    for f in fl:
        if not isinstance(f, Mapping) or set(f) not in ({"code", "reason"}, {"doc", "reason"}):
            raise BrandError(bad)
        key = "code" if "code" in f else "doc"
        if not isinstance(f["reason"], str) or not f["reason"].strip() or isinstance(f[key], bool) \
                or not isinstance(f[key], (str, int)) or not str(f[key]).strip():
            raise BrandError(bad)
        out.append({key: norm_code(f[key]) if key == "code" else str(f[key]).strip(), "reason": f["reason"].strip()})
    cfg["flag_lines"] = out


def _text_templates(cfg, source):
    """title_tag and body_html may hold only their own {tokens}; any other brace is refused, as for join_key."""
    for key, fields in TEXT_TEMPLATES.items():
        tpl = cfg[key]
        if not isinstance(tpl, str):
            raise BrandError(f"{source}: {key} is a text template, got {tpl!r}")
        rest = _tokens(fields).sub("", tpl)
        if "{" in rest or "}" in rest:
            bad = re.findall(r"\{[^{}]*\}?", rest)
            raise BrandError(f"{source}: {key} {tpl!r} may use only " + ", ".join("{" + f + "}" for f in fields)
                             + ", each written exactly so (no format specs, conversions or other braces)"
                             + (f"; not allowed: {', '.join(bad)}" if bad else ""))


def _linesheet_keys(cfg, source):
    """subcategory_types and export_styles, checked at load: each a set of 'printed: value' lines."""
    def word(x):   # a printed name or code: text, or a number YAML read as one
        return not isinstance(x, bool) and isinstance(x, (str, int)) and bool(str(x).strip())

    def types(v):
        vals = [v] if isinstance(v, str) else v if isinstance(v, list) and v else None
        return vals is not None and all(isinstance(x, str) and x.strip() for x in vals)
    sub = cfg.get("subcategory_types")
    if sub is not None:
        if not isinstance(sub, Mapping) or not all(word(k) and types(v) for k, v in sub.items()):
            raise BrandError(f"{source}: subcategory_types is a list of 'Subcategory or Category: Type' lines, each "
                             f"Type without its gender (or a list of them, or a full Type), got {sub!r}")
        cfg["subcategory_types"] = {" ".join(str(k).split()).upper(): v for k, v in sub.items()}
    styles = cfg.get("export_styles")
    if styles is None:
        return
    if not isinstance(styles, Mapping) or not styles or not all(word(x) for kv in styles.items() for x in kv):
        raise BrandError(f"{source}: export_styles is a list of 'OC style: the style the order exports print' lines, "
                         f"got {styles!r}")
    pairs = {norm_code(k): norm_code(v) for k, v in styles.items()}
    same = [k for k, v in pairs.items() if k == v]
    twice = sorted(v for v, n in collections.Counter(pairs.values()).items() if n > 1)
    if same or twice:
        raise BrandError(f"{source}: export_styles names each export style once, for an OC style printed another way"
                         + (f"; the same on both sides: {', '.join(same)}" if same else "")
                         + (f"; named for two OC styles: {', '.join(twice)}" if twice else ""))
    cfg["export_styles"] = pairs


def _plain(v):
    if isinstance(v, Mapping):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


def _finish(data, source, name, paths=False):
    if data is None:
        data = {}
    if not isinstance(data, Mapping):
        raise BrandError(f"{source}: a brand config is a set of 'key: value' lines, got {type(data).__name__}")
    unknown = [k for k in data if k not in KEYS]
    if unknown:   # fail closed: a misspelt key would be ignored (`on_hold:` loaded a brand unheld)
        raise BrandError(f"{source}: unknown key{'s' if len(unknown) > 1 else ''} "
                         f"{', '.join(repr(k) for k in unknown)}: a typo? A brand config reads only the keys "
                         "oc/brands/example.yaml and oc/README.md describe, so nothing loads until it is fixed")
    cfg = copy.deepcopy(DEFAULTS)
    cfg.update(data)
    cfg.pop("season", None)   # picked per run (with_season); a season an old config carries is never used
    missing = [k for k in REQUIRED if cfg.get(k) in (None, "")]
    if missing:
        raise BrandError(f"{source}: missing {missing}")
    _reader_keys(cfg, data, source)
    _text_templates(cfg, source)
    _numbers(cfg, source)
    _sku_prefix(cfg, source)
    _linesheet_keys(cfg, source)
    for h in cfg["history"]:
        if not isinstance(h, Mapping) or not h.get("path") or not h.get("label"):
            raise BrandError(f"{source}: each history entry needs a label and a path, got {h!r}")
        h["path"] = os.path.expanduser(h["path"])
    cfg["history_files"] = [dict(label=h["label"], file=os.path.basename(h["path"])) for h in cfg["history"]]
    if not paths:
        cfg["history"] = []
    cfg["_path"] = str(source)
    cfg["_name"] = name or "brand"
    return cfg
