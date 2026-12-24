"""Field resolvers shared by `draft` (whole PO from the OC) and `complete`
(fill the blanks of a PO someone started by hand).

Every resolver returns (value, source, detail). Sources, in trust order:
  OC, catalog  -> green   (read from the confirmation or the live store, same style)
  OC (AI read) -> amber   (read from the confirmation by the AI reader)
  OC (AI read), size not live -> red (an AI-read size the live product does not have)
  price needed -> red    (a NEW retail price left blank: no RRP in AUD from the brand)
  cart, history, rule -> amber (the selling-session cart, past POs, or a brand rule)
  AI-drafted, check -> amber (a NEW title, colour words or colour family drafted by AI; oc/agent/titles.py)
  tool draft, check -> amber (a NEW product's house description, oc/describe.py; never green)
  guess -> red            (nothing to go on)
A NEW product's retail price is never resolved from the catalog, past POs or other styles: only from a
brand RRP in AUD (see Resolver.retail). Past POs still feed Type and size runs.
A new SKU is "rule" (amber), or "derived from live, check" (brand.DERIVED) or "not live, check" (brand.NOT_LIVE),
both amber, as the brand config's sku_prefix_from marks its season half.
"""
import collections
import html
import re

from .brand import DEFAULT_JOIN_KEY, DEFAULTS, DERIVED, NOT_LIVE, fill_text, prefix_gender, prefix_mark, sku_prefix
from .cart import style_title
from .util import cost_currency, iso_currency, norm_code, norm_size, sort_sizes, size_key, title_colour, slug

GREEN, AMBER, RED = "green", "amber", "red"
NEEDED = "price needed"   # a NEW retail price left blank for a person to fill: red
NO_RRP = "price needed, no RRP from brand"
AI_OC = "OC (AI read)"   # a value the AI reader took from the OC: never green, however well it passed the gates
AI_NEW_SIZE = "OC (AI read), size not live"   # an AI-read size the live product does not have: red
CART_OC = "cart, not confirmed"   # a quantity or price read from a cart drafted before its OC (oc/cartorder.py): amber
PRIOR = "prior PO"   # a NEW retail price typed into the PO drafted from the cart, carried to the OC's draft: amber
OFF_RUN = "OC, outside the live size run"   # a new size in another size system than the live product's: amber
UNKNOWN_SIZE = "OC, a size name the brand does not use"   # in no size system, or on no live product of the brand: amber
AI_DRAFT = "AI-drafted, check"   # a NEW title, colour words or colour family drafted by AI: never green
GENDERS = ("MEN", "WOMEN", "UNISEX")
# A colour description is copied into a title; anything outside these is a garbled export ('Peach Pur}e').
CLEAN_COLOUR = re.compile(r"[^\w\s/&'.,()+-]")
COLOUR = {"OC": GREEN, AI_OC: AMBER, AI_NEW_SIZE: RED, NEEDED: RED, "catalog": GREEN, "cart": AMBER, "history": AMBER,
          AI_DRAFT: AMBER,
          "rule": AMBER, "guess": RED, CART_OC: AMBER, PRIOR: AMBER, OFF_RUN: AMBER, UNKNOWN_SIZE: AMBER}
RANK = {GREEN: 0, AMBER: 1, RED: 2}
TOOL_DRAFT = "tool draft, check"   # a NEW product's house description drafted from order-time facts (oc/describe.py)
COLOUR[TOOL_DRAFT] = AMBER
EXPORT = "order export"   # a product fact read from the brand's MAIN or PRE order export (oc/orderexport.py): amber
COLOUR[EXPORT] = AMBER


def worse(a, b):
    """The less trusted of two sources (b on a tie)."""
    return a if RANK[COLOUR[a]] > RANK[COLOUR[b]] else b


COLOUR[DERIVED] = AMBER   # a new SKU whose prefix was derived from live SKUs: check it
COLOUR[NOT_LIVE] = AMBER   # a new SKU whose prefix no live SKU shows (kept from a hand PO): check it


def split_code(code):
    """'S99WZ0004P0004 T0004' -> ('S99WZ0004', 'S99WZ0004P0004', 'T0004')."""
    code = norm_code(code)
    body, _, colour = code.partition(" ")
    return body[:9], body, colour


STYLE_WIDTH = {"otb": 9}   # built-in readers whose style code has one length: otb.STYLE matches 9 characters


def vote_key(brand):
    """How the colour vote reads a code, from the brand's join_key and reader: key(body, colour, style=None) ->
    (colour code, fabric), from the code's text before and after its first space and, when known, its OC line's
    style. The one reading for the vote here and the AI title evidence (oc/agent/titles.py).

    The colour code is "" when there is none to vote on: a colour-less join_key, a reader that printed no colour,
    or a "{style} {fabric} {colour}" code missing one of the two. The fabric is None unless the config says where
    it is, and then the vote also counts only as "same colour code":
      "{style} {fabric} {colour}": inside the colour code compared, so every code of that colour code shares it;
      "{style}{fabric} {colour}" read by a reader whose style has one length w (otb, Margiela and MM6: 9): body[w:],
        and None for a line whose own style is not w characters (an AI read of that brand's OC);
      anything else, the same join_key read by a sheet, joor or ai reader included: None, since nothing says
        where the style ends (Diesel, Lemaire and Stone Island styles are not 9 characters)."""
    head, _, tail = ((brand or {}).get("join_key") or DEFAULT_JOIN_KEY).partition(" ")
    width = STYLE_WIDTH.get((brand or {}).get("adapter")) if head == "{style}{fabric}" else None
    inside = "{fabric}" in tail

    def key(body, colour, style=None):
        if inside:
            return (colour, "") if " " in colour else ("", None)
        if width and (style is None or len(norm_code(style)) == width):
            return colour, body[width:]
        return colour, None
    return key


# General Types whose products were sorted again into Types named beside them, not under them, so expected_tags
# cannot tell: each with what its products became (the 2026-12-22/23 retype; 'HEELS' stands for every HEELS subtype).
# The name is still right for some products: a live one carrying it was looked at, an ARCHIVED one or a past PO was not.
RESORTED = {
    "WOMEN SHOES PUMPS": ("WOMEN SHOES HEELS", "WOMEN SHOES MULES", "WOMEN SHOES SLINGBACKS", "WOMEN SHOES MARY JANE",
                          "WOMEN SHOES BALLERINAS", "WOMEN SHOES SANDALS HEELED", "WOMEN SHOES SANDALS THONG"),
    "WOMEN SHOES FLATS": ("WOMEN SHOES BALLERINAS", "WOMEN SHOES MULES", "WOMEN SHOES SLINGBACKS",
                          "WOMEN SHOES MARY JANE", "WOMEN SHOES SANDALS FLAT", "WOMEN SHOES SANDALS THONG"),
    "WOMEN ACCS HATS HATS": ("WOMEN ACCS HATS BUCKET",),
    "MEN ACCS HATS HATS": ("MEN ACCS HATS BUCKET", "MEN ACCS HATS CAPS"),
}


def split_types(types):
    """The general Types the store has split: those another registered Type goes on from ('WOMEN SHOES BOOTS' once
    'WOMEN SHOES BOOTS ANKLE' is there). A Type meant to stay beside others is named beside them, not above them
    ('... T-SHIRTS SHORT SLEEVE' has no '... T-SHIRTS')."""
    types = set(types)
    return {" ".join(w[:n]) for w in (t.split(" ") for t in types) for n in range(1, len(w))} & types


def _became(old, t):
    """Whether a product on the old general Type may be a `t` now: a subtype of it, or for a RESORTED one the Type
    itself or one its products were sorted into. A boot is never a sneaker because both are shoes."""
    return any((t + " ").startswith(k + " ") for k in (old, *RESORTED.get(old, ())))


class Resolver:
    def __init__(self, brand, catalog, history, tag_lookup, oc_lines=None, cart=None, exports=None):
        self.b = brand
        self.cur = cost_currency(brand)
        self.cat = catalog
        self.hist = history
        self.types = set(t for t in tag_lookup if t and t != "nan")
        self.split = split_types(self.types)
        self.type_was = {}                 # code -> the split or re-sorted general Type its evidence still carries
        self.type_was_why = {}             # code -> what said so: the sibling, past PO, vote or table line
        self._old = None                   # (that Type, what said it), the first the running product_type passed over
        self.type_fallbacks = []           # (code, the Type taken, why): a Type no live or past-PO sibling gave
        self.type_disputes = []            # (code, level label, the Types siblings carry, the Type taken, its season)
        self.oc = {}                       # code -> OC line (with doc)
        for l in oc_lines or []:
            if l["code"]:                  # a flagged line with its code left blank names no product
                self.oc[l["code"]] = l
        # a NEW line under a code the OC does not print (draft.join_alt: export_styles) -> the code it prints
        self.printed = {l["code"]: l["printed_code"] for l in oc_lines or [] if l.get("printed_code")
                        and catalog.match(l["code"], brand.get("match_ignore") or "")[0] is None}
        self.cart = cart or {}
        self._cart_rows = self.cart.get("rows", {})
        if exports:   # order export rows (oc/orderexport.py) are read as cart rows; the cart's own row first
            self._cart_rows = {**exports["rows"], **self._cart_rows}
        self._next_sku = {}                # prefix -> the next number to try
        self.used_skus = set()
        self.prefixes = collections.Counter()   # (prefix, gender) -> new SKUs drafted, for the draft's check
        self.vote_key = vote_key(brand)
        self.bar = brand.get("colour_vote_bar", DEFAULTS["colour_vote_bar"])   # the share a colour vote's winner needs

    # ---- siblings ---------------------------------------------------------
    def _rank(self, ps):
        return sorted(ps, key=lambda p: (p["status"].upper() == "ARCHIVED", -_created(p)))

    def siblings(self, code, level="fabric", product_class=None):
        """Live products of the same style+fabric, or of the same style in another fabric. A catalog code carrying a
        brand `code_prefix` (Stone Island's season, K2S15) is read without it. Under type_backed_only and given the
        line's product class, another fabric's product counts only when its title says that class: an LS T-SHIRT
        never takes a sibling SS T-Shirt's Type or title."""
        style, body, colour = split_code(code)
        key = body if level == "fabric" else style
        out = [p for p in self.family(key) if p["code"] != norm_code(code)]
        if level == "style":
            out = [p for p in out if not self.bare(p["code"]).startswith(body)]
            if product_class and self.b.get("type_backed_only"):
                out = [p for p in out if self.says_class(p["title"], product_class)]
        return self._rank(out)

    def bare(self, code):
        """A catalog code without the brand's code_prefix: 'K2S15Z700005ZP005 ZC001' -> 'Z700005ZP005 ZC001'."""
        pre = self.b.get("code_prefix")
        return re.sub(rf"^(?:{pre})", "", code) if pre else code

    def family(self, key):
        """The catalog's products whose code, read without the brand's code_prefix, starts with `key`."""
        if not self.b.get("code_prefix"):
            return self.cat.style_family(key)
        return [p for c, ps in self.cat.by_code.items() if self.bare(c).startswith(key) for p in ps]

    def archived_matches(self, code):
        """ARCHIVED catalog products whose code, read without the brand's code_prefix, is this code."""
        return [p for c, ps in self.cat.by_code.items() if self.bare(c) == norm_code(code) for p in ps
                if p["status"].upper() == "ARCHIVED"]

    @staticmethod
    def says_class(title, product_class):
        """True when a title names the product class as printed ('LS T-SHIRT' in 'LS T-Shirt in Black'), any case,
        hyphen or space alike, a plural s either side."""
        words = re.sub(r"[-\s]+", " ", (product_class or "").strip().lower()).rstrip("s")
        text = re.sub(r"[-\s]+", " ", (title or "").lower())
        return bool(words) and re.search(rf"(?<!\w){re.escape(words)}s?(?!\w)", text) is not None

    def history_siblings(self, code, level="fabric"):
        style, body, _ = split_code(code)
        key = body if level == "fabric" else style
        return [r for c, rs in self.hist.by_code.items() if c.startswith(key) and c != norm_code(code) for r in rs]

    # ---- cart ---------------------------------------------------------------
    def cart_row(self, code):
        """The cart row for this exact style+fabric+colour, or None. Never matched on
        the colour code alone (fabric-scoped colour codes). A NEW line under the store's spelling of a style its OC
        misprints finds its row by the code the OC prints, as an order export keys it (orderexport.read)."""
        if code in self.printed and norm_code(code) not in self._cart_rows:
            return self._cart_rows.get(norm_code(self.printed[code]))
        return self._cart_rows.get(norm_code(code))

    def cart_why(self, row, what):
        return f"{row.get('where') or self.cart['label'] + ' row ' + str(row['row'])}: {what}"

    def src(self, row):
        """The source of a value a linesheet row gave: "cart", or EXPORT for a row of an order export."""
        return row.get("source") or "cart"

    def whose(self, row):
        """"the cart's", or the order export's file name with "'s"."""
        return f"{row['label']}'s" if row.get("source") == EXPORT else "the cart's"

    def gender_of(self, code, oc_gender):
        """OC gender, else the cart's (Female/Male); Unisex and blank stay None."""
        if oc_gender:
            return oc_gender
        row = self.cart_row(code)
        return row["gender"] if row else None

    def product_class_of(self, code, oc_class):
        if (oc_class or "").strip():
            return oc_class
        row = self.cart_row(code)
        return row["style_name"] if row else oc_class

    # ---- colour -------------------------------------------------------------
    def _colour_votes(self, code, field):
        """Votes for a colour attribute from products sharing the colour code.

        Same fabric+colour first, where the config says where the fabric is (vote_key). Across fabrics only when
        the catalog's own uses of that colour code agree (at least 2 products): Margiela's numeric RTW colour codes
        mean different colours on different fabrics, its T-codes do not. A code with no colour code (a colour-less
        join_key, or none printed) gets no vote: every colour-less live code would "share" it.

        (value, n, tot, how, blank, short). Each tier counts every product it saw, a blank one (no title colour, no
        colour family) against the winner: the winner needs the brand's colour_vote_bar of them (default 0.6, 60%),
        in the same fabric too, so "2 of 5, 3 blank" is no vote. A tier holding only blanks says nothing, and the next
        one is asked. A same-fabric tier whose products disagree is no vote, never overruled by other fabrics. When
        the bar alone refuses a tier's leader, `short` is that leader and n and how are its (bar_refusal words it);
        otherwise short is None.
        """
        _, body, colour = split_code(code)
        line = self.oc.get(code)
        colour, fabric = self.vote_key(body, colour, line["style"] if line else None)
        if not colour:
            return None, 0, 0, None, 0, None
        same, cross = collections.Counter(), collections.Counter()   # value -> products, "" -> blank ones
        for c, ps in self.cat.by_code.items():
            cb, _, cc = c.partition(" ")
            if cc != colour:
                continue
            for p in ps:
                v = p[field] or ""
                (same if self.same_fabric(fabric, cb, cc) else cross)[v.upper() if field == "colour_family" else v] += 1
        seen = 0
        for votes, least, how in ((same, 1, "same fabric+colour"), (cross, 2, "same colour code")):
            tot, blank = sum(votes.values()), votes.pop("", 0)
            seen += tot
            if votes:
                v, n = votes.most_common(1)[0]
                if n >= least and n / tot >= self.bar:
                    return v, n, tot, how, blank, None
                return (None, n, tot, how, blank, v) if n >= least else (None, 0, tot, None, blank, None)
        return None, 0, seen, None, seen, None

    def bar_refusal(self, how, colour, said, n, tot, blank):
        """The Why of a vote a brand's own colour_vote_bar refused, e.g. "same colour code 001 titled 'Black' on 7 of
        10 product(s), below the 80% this brand's colour vote needs" (said: what the leader says; None when the bar
        refused nothing). "" at the default bar, whose refusals keep the wording they had before it was a config key."""
        if said is None or self.bar == DEFAULTS["colour_vote_bar"]:
            return ""
        return f"{how} {colour} {said} on {share(n, tot, blank)}, below the {self.bar * 100:g}% this brand's colour " \
            "vote needs"

    def same_fabric(self, fabric, body, colour):
        """Whether a code (its body and colour code) has this fabric, as vote_key reads it; never for a fabric of None."""
        return fabric is not None and self.vote_key(body, colour)[1] == fabric

    def colour_name(self, code, own=None, printed=False):
        """(name, source, why) for a NEW product's colour. `own` is the OC line's own colour description, used only
        when neither the catalog nor a cart names the colour code (brand colour_name_from_oc), or before the catalog
        when `printed` (brand colour_name_printed: the code is a per-style guess, so its catalog name may be another
        colour's)."""
        _, body, colour = split_code(code)
        v, n, tot, how, blank, short = self._colour_votes(code, "title_colour")
        refused = self.bar_refusal(how, colour, short and f"titled '{short}'", n, tot, blank)
        row = self.cart_row(code)
        if row and row["colour"]:
            name = tidy_colour(row["colour"])
            odd = sorted(set(CLEAN_COLOUR.findall(name)))
            if odd:
                return name, "guess", self.cart_why(row, f"Color Description '{row['colour']}' carries "
                                                         f"unexpected character(s) {' '.join(odd)}; retype it")
            if v and how == "same fabric+colour" and v.casefold() == name.casefold():
                return v, "catalog", (f"{how} {colour} titled '{v}' on {share(n, tot, blank)}; "
                                      + self.cart_why(row, "Color Description agrees"))
            return name, self.src(row), self.cart_why(row, f"Color Description '{row['colour']}'") + (
                f"; {refused}" if refused else "")
        if printed and own and str(own).strip() and not CLEAN_COLOUR.findall(str(own)):
            return tidy_colour(str(own).lower()), "OC", (f"the order's colour '{str(own).strip()}' (colour_name_printed: "
                                                         f"colour code {colour} is a per-style guess)")
        if v:
            return v, "catalog", f"{how} {colour} titled '{v}' on {share(n, tot, blank)}"
        if own and str(own).strip() and not CLEAN_COLOUR.findall(str(own)):
            return tidy_colour(str(own).lower()), "OC", (f"the order's colour description '{str(own).strip()}' "
                                                         f"(colour code {colour} has no name in the catalog)")
        why = f"colour code {colour} not in the catalog" if not tot else \
            f"colour code {colour} names disagree across {tot} catalog products"
        if blank:
            why = f"colour code {colour}: no name on {self.bar * 100:g}% of its {tot} catalog products " \
                f"({blank} untitled)"
        if refused:
            why = refused
        if not colour:
            why = f"{norm_code(code)} carries no colour code (join_key {self.b.get('join_key') or DEFAULT_JOIN_KEY})"
        return colour, "guess", why + "; the OC has no colour description"

    def colour_family(self, code, colour_name):
        """Same fabric+colour in the catalog first (the house's own call on this
        fabric's colour). With a cart row, its colour description through the brand
        keywords comes next, ahead of other fabrics' use of the colour code."""
        _, _, colour = split_code(code)
        v, n, tot, how, blank, short = self._colour_votes(code, "colour_family")
        refused = self.bar_refusal(how, colour, short and f"is {short}", n, tot, blank)
        note = f"; {refused}" if refused else ""
        row = self.cart_row(code)
        if v and (how == "same fabric+colour" or row is None):
            return v, "catalog", f"{how} {colour} is {v} on {share(n, tot, blank)}"
        fam = self.keyword_family(colour_name)
        if row is not None and fam and v == fam:
            return v, "catalog", f"{how} {colour} is {v} on {share(n, tot, blank)}; " + \
                self.cart_why(row, f"colour '{colour_name}' agrees")
        if row is not None and fam:
            other = f"; other fabrics' {colour} is {v} in the catalog" if v and v != fam else ""
            return fam, self.src(row), self.cart_why(row, f"colour '{colour_name}' matches the {fam} keyword list{other}") \
                + note
        if v:
            return v, "catalog", f"{how} {colour} is {v} on {share(n, tot, blank)}"
        if fam:
            return fam, "rule", f"'{colour_name}' matches the {fam} keyword list" + note
        return "", "guess", f"no colour family for '{colour_name}'" + note

    def keyword_family(self, colour_name):
        """Family whose keyword appears earliest in the name, so 'Black/Camel' is
        BLACK and 'Turkish Coffee/Black' is BROWN; a tie keeps config order."""
        low = (colour_name or "").lower()
        best = None
        for fam_name, words in self.b["colour_families"].items():
            for w in words:
                m = re.search(r"\b" + re.escape(w.lower()) + r"\b", low)
                if m and (best is None or m.start() < best[0]):
                    best = (m.start(), fam_name)
        return best[1] if best else None

    # ---- type ---------------------------------------------------------------
    def _usable(self, t, where, live=False, note=True):
        """Whether evidence carrying Type `t` may give a NEW line that Type: never one the store has split, and a
        RESORTED one only from a live product. The first one passed over is kept for the blank cell's note."""
        if t not in self.types:
            return False
        if t in self.split or (t in RESORTED and not live):
            if note:
                self._old = self._old or (t, f"{where} is on the old Type {t}")
            return False
        return True

    def _general(self, t):
        """The split general Type `t` is a subtype of, or None."""
        return next((g for g in sorted(self.split) if t.startswith(g + " ")), None)

    def product_type(self, code, product_class, gender):
        """(Type, source, why) of a NEW line. Evidence on an old general Type (_usable) is passed over, and what is
        found after it must be what such a product may be now (_became), else the cell is blank with the old Type named
        (Colwyn: "leave empty if unsure")."""
        self._old = None
        t, src, why = self._product_type(code, product_class, gender)
        if t and (self._old is None or _became(self._old[0], t)):
            if self._fell_back:
                if self._old:
                    why = f"{why}; {self._old[1]}"
                self.type_fallbacks.append((code, t, why))
            return t, src, why
        if self._old is None:
            return t, src, why
        old, what = self._old
        self.type_was[code] = old
        self.type_was_why[code] = what
        subs = sorted(x[len(old) + 1:] for x in self.types if x.startswith(old + " "))
        said = f"the store has split it into {', '.join(subs)}" if subs else "its products were sorted again"
        return "", "guess", (f"left blank for the buyer: {what}, and {said}"
                             + (f"; {why} says {t}, which a product on {old} may not be" if t else ""))

    def _product_type(self, code, product_class, gender):
        self._fell_back = False
        strict = self.b.get("type_backed_only")
        for level, label in (("fabric", "same style+fabric"), ("style", "same style")):
            typed = []
            for p in self.siblings(code, level, product_class):   # best first: an old Type after a good one is no news
                if self._usable(p["type"], f"{label}: {p['title']} ({p['code']})", p["status"].upper() != "ARCHIVED",
                                note=not typed):
                    typed.append(p)
            if typed:
                kinds = sorted({p["type"] for p in typed})
                if len(kinds) > 1 and strict:
                    self.type_disputes.append((code, label, kinds, "", None))
                    return "", "guess", f"{label} siblings disagree ({', '.join(kinds)}): left blank for the buyer"
                if len(kinds) == 1 or not self.b.get("type_newest_season"):
                    p = typed[0]
                    return p["type"], "catalog", f"{label}: {p['title']} ({p['code']})"
                p = max(typed, key=lambda q: (q["status"].upper() != "ARCHIVED", season_rank(q.get("season")),
                                              -typed.index(q)))
                self.type_disputes.append((code, label, kinds, p["type"], p.get("season")))
                return p["type"], "catalog", (f"{label}: {p['title']} ({p['code']}, {p.get('season') or 'no season'}); "
                                              f"siblings disagree ({', '.join(kinds)}): the newest season's Type")
            for r in self.history_siblings(code, level):
                where = f"{label} in {r['season']} PO: {r['title']}"
                if (level == "fabric" or self.says_class(r.get("title"), product_class)) and self._usable(r["type"], where):
                    return r["type"], "history", where
        self._fell_back = True
        return self._type_fallback(code, product_class, gender)

    def _type_fallback(self, code, product_class, gender):
        """A Type no sibling gives: live products of the style family titled with the line's own product class
        ('CARDIGAN' -> the Type the family's cardigans carry), then the family vote (live products and past-PO size
        rows), then the brand's product_class_types and the cart's Subcategory.
        Both title match and the ban on the family vote are brand type_backed_only: a title match needs at least
        TITLE_MATCH_MIN products and 80% of them on one Type, and a Type nothing backs is left blank for the buyer
        (Colwyn, 2026-12-11: "leave empty if unsure"). Off, the family vote stands as before."""
        style, body, _ = split_code(code)
        fam = style[:5]
        live = [p for p in self.family(fam) if p["type"] in self.types]

        def on_sale(t):
            return any(p["type"] == t and p["status"].upper() != "ARCHIVED" for p in live)
        strict = self.b.get("type_backed_only")
        for words in class_words(product_class) if strict else ():
            said = re.compile(rf"(?i)(?<!\w){re.escape(words)}s?(?!\w)")
            cnt = collections.Counter(p["type"] for p in live if said.search(p["title"] or ""))
            if cnt:
                (t, n), = cnt.most_common(1)
                if n >= TITLE_MATCH_MIN and n / sum(cnt.values()) >= 0.8 and (gender is None or t.startswith(gender + " ")) \
                        and self._usable(t, f"style family {fam}, titled '{words.title()}',", on_sale(t)):
                    return t, "rule", (f"style family {fam}: {t} on {n} of {sum(cnt.values())} live products "
                                          f"titled '{words.title()}'" + self._cart_says(code, t, gender))
        cnt = collections.Counter()
        if not strict:
            cnt.update(p["type"] for p in live)
            cnt.update(r["type"] for c, rs in self.hist.by_code.items() if c.startswith(fam) for r in rs
                       if r["type"] in self.types)
        if cnt:
            (t, n), = cnt.most_common(1)
            share = n / sum(cnt.values())
            where = f"style family {fam} ({n} of {sum(cnt.values())} products)"
            if share < 0.6 or not (gender is None or t.startswith(gender + " ")):
                pass
            elif self._general(t):   # a family holds every dress of the brand: it says a dress, never which
                self._old = self._old or (self._general(t), f"{where} is mostly {t}, too little to pick a subtype on")
            elif self._usable(t, where, on_sale(t)):
                return t, "history", f"style family {fam}: {t} on {n} of {sum(cnt.values())} products" \
                    + self._cart_says(code, t, gender)
        pc = (product_class or "").strip().upper()
        g = gender or self.b["default_gender"]
        t, rest = self._table_type(self.b["product_class_types"].get(pc), g, f"product class '{product_class}'")
        if t:
            return t, "rule", f"product class '{product_class}' -> {rest} (brand table, gender {g})"
        row = self.cart_row(code)
        if row and row["subcategory"]:
            t, rest = self._table_type(self.b.get("subcategory_types", {}).get(row["subcategory"].upper()), g,
                                       f"Subcategory '{row['subcategory']}'")
            if t:
                return t, self.src(row), self.cart_why(row, f"Subcategory '{row['subcategory']}' -> {rest} "
                                                     f"(brand subcategory_types, gender {g})")
            t, rest, cls = self._subcategory_as_class(row["subcategory"], g)
            if t:
                return t, self.src(row), self.cart_why(row, f"Subcategory '{row['subcategory']}' read as product class "
                                                     f"'{cls}' -> {rest} (brand product_class_types, gender {g})")
        if row and row.get("category"):   # an order export's Category ('BALLERINAS'), after its Subcategory
            t, rest = self._table_type(self.b.get("subcategory_types", {}).get(row["category"].upper()), g,
                                       f"Category '{row['category']}'")
            if t:
                return t, self.src(row), self.cart_why(row, f"Category '{row['category']}' -> {rest} "
                                                            f"(brand subcategory_types, gender {g})")
            t, rest, cls = self._subcategory_as_class(row["category"], g)
            if t:
                return t, self.src(row), self.cart_why(row, f"Category '{row['category']}' read as product class "
                                                            f"'{cls}' -> {rest} (brand product_class_types, gender {g})")
        if row and row.get("source") == EXPORT:
            return "", "guess", (f"no Type for product class '{product_class}', Subcategory '{row['subcategory']}' or "
                                 f"Category '{row['category']}' ({row['where']}): add one to the brand's "
                                 "subcategory_types")
        return "", "guess", f"no Type for product class '{product_class}'" + \
            (f" or cart subcategory '{row['subcategory']}'" if row and row["subcategory"] else "")

    def _cart_says(self, code, t, gender):
        """'; the cart's Subcategory ... says <Type>: check which' when this style's cart row maps to another Type."""
        row = self.cart_row(code)
        if not row or not row["subcategory"]:
            return ""
        g = gender or self.b["default_gender"]
        alt = self._table_type(self.b.get("subcategory_types", {}).get(row["subcategory"].upper()), g)[0] \
            or self._subcategory_as_class(row["subcategory"], g)[0]
        return f"; {self.whose(row)} Subcategory '{row['subcategory']}' says {alt}: check which" if alt and alt != t else ""

    def _subcategory_as_class(self, subcategory, gender):
        """A cart Subcategory looked up as an OC product class, as printed and then singular: OTB's carts print
        'Sportsjackets' and 'Ballet Shoes' where its OCs print SPORTSJACKET and BALLET SHOE."""
        sub = subcategory.strip().upper()
        for cls in dict.fromkeys((sub, sub[:-1] if sub.endswith("S") else sub)):
            t, rest = self._table_type(self.b["product_class_types"].get(cls), gender, f"cart '{subcategory}'")
            if t:
                return t, rest, cls
        return None, None, None

    def _table_type(self, entry, gender, where="the brand table"):
        """A brand-table entry is a Type without gender, a list of them (first valid
        for the gender wins), or a full Type starting with MEN/WOMEN/UNISEX. A split general Type is passed over
        (_usable); a RESORTED one stands, since the table says it on purpose."""
        for rest in ([entry] if isinstance(entry, str) else entry or []):
            t = rest if rest.split(" ", 1)[0] in GENDERS else f"{gender} {rest}"
            if self._usable(t, f"{where} in the brand table", live=True):
                return t, rest
        return None, None

    # ---- title --------------------------------------------------------------
    def title(self, code, product_class, colour_name):
        """(title, source, why) of a NEW product: the stem of a live product of the same style and fabric, else the
        Name of the order export row it joins (export_name), else a same-style product's stem, else the cart's Style
        Name when it is the product class, else the product class the OC prints, title-cased (red)."""
        for level, label in (("fabric", "same style+fabric"), ("style", "same style")):
            named = self.export_name(code, colour_name) if level == "style" else None
            if named:
                return named
            stems = collections.Counter()
            first = {}
            for p in self.siblings(code, level, product_class):
                if p["status"].upper() == "ARCHIVED" or not p["stem"]:
                    continue
                stems[p["stem"]] += 1
                first.setdefault(p["stem"], p)
            if not stems:
                for p in self.siblings(code, level, product_class):
                    if p["stem"]:
                        stems[p["stem"]] += 1
                        first.setdefault(p["stem"], p)
            if stems:
                stem = max(stems, key=lambda s: (stems[s], -list(first).index(s)))
                return f"{stem} in {colour_name}", "catalog", f"{label}: stem of '{first[stem]['title']}'"
        row = self.cart_row(code)
        if row and row["style_name"] and product_class == row["style_name"]:
            return f"{style_title(row['style_name'])} in {colour_name}", self.src(row), \
                self.cart_why(row, f"Style Name '{row['style_name']}' in house style")
        stem = " ".join(w.capitalize() for w in re.split(r"\s+", (product_class or "").strip()) if w)
        return f"{stem} in {colour_name}", "guess", f"product class '{product_class}' title-cased"

    def export_name(self, code, colour_name):
        """(title, EXPORT, why) from the Name of the order export row this NEW line joins, in house style, or None.
        It comes before a same-style product of another fabric, which is another product, and before anything the OC
        prints: a Richemont OC prints the material where the product class goes ('SHINY GOATSKIN')."""
        row = self.cart_row(code)
        if row is None or row.get("source") != EXPORT or not row["style_name"]:
            return None
        return f"{style_title(row['style_name'])} in {colour_name}", EXPORT, self.cart_why(
            row, f"Name '{row['style_name']}' in house style, Season {row.get('season_raw') or '(blank)'}")

    # ---- sizes --------------------------------------------------------------
    def _size_kin(self, ptype):
        """The Types whose past size runs fit a product of `ptype`: a split general Type and all its subtypes run
        alike, and the old seasons are on the general one; any other Type only itself."""
        if not ptype:
            return []
        top = ptype if ptype in self.split else self._general(ptype)
        return [ptype] if top is None else sorted(t for t in self.types if (t + " ").startswith(top + " "))

    def size_run(self, code, ordered, ptype):
        ordered = set(sort_sizes(ordered))
        for level, label in (("fabric", "same style+fabric"), ("style", "same style")):
            live = [p for p in self.siblings(code, level) if p["status"].upper() != "ARCHIVED"]
            run = {v["size"] for p in live for v in p["variants"] if v["size"]}
            if run:
                return sort_sizes(run | ordered), "catalog", \
                    f"{label}: sizes stocked across {len(live)} live product(s) ({live[0]['title']}...)"
        ptype = ptype or self.type_was.get(code, "")   # a blank Type still says what the product is
        kin = self._size_kin(ptype)
        runs = sum((self.hist.runs_for_type(t) for t in kin), collections.Counter())
        fits = [(n, r) for r, n in runs.items() if ordered <= set(r)]
        if fits:
            n, r = max(fits, key=lambda t: (t[0], len(t[1])))
            return sort_sizes(r), "history", f"most common {ptype} run holding the ordered sizes ({n} past products)"
        cat_runs = collections.Counter()
        for p in self.cat.products.values():
            if p["type"] in kin and p["status"].upper() != "ARCHIVED":
                cat_runs[tuple(sort_sizes(v["size"] for v in p["variants"]))] += 1
        fits = [(n, r) for r, n in cat_runs.items() if ordered <= set(r)]
        if fits:
            n, r = max(fits, key=lambda t: (t[0], len(t[1])))
            return sort_sizes(r), "catalog", f"most common live {ptype} run holding the ordered sizes ({n} products)"
        row = self.cart_row(code)
        if row and row["available_sizes"] and ordered <= set(row["available_sizes"]):
            return sort_sizes(row["available_sizes"]), self.src(row), self.cart_why(row, "Available Sizes (no run found)")
        return sort_sizes(ordered), "OC", "ordered sizes only (no run found)"

    # ---- price --------------------------------------------------------------
    def cost(self, eur):
        return round(eur * self.b["cost_multiplier"], 2)

    def retail(self, code, line):
        """(price | None, source, why) for a NEW product. Only a brand-supplied RRP in AUD is a price (Colwyn,
        2026-11-12, "we can keep price blank unless theres an rrp"): the OC line's own RRP column, else a nonzero
        Sugg. Retail in the cart. Never a live sibling, another style, a past PO or a ratio. An RRP in another or
        an unknown currency is named in the Why and never used; it is never raised to the margin floor either."""
        offers = []
        if line and line.get("rrp"):
            where = f"{line['doc']} line {line['line_no']}" + (f", {line['rrp_found']}" if line.get("rrp_found") else "")
            offers.append(("OC", line["rrp"], line.get("rrp_currency"), where))
        row = self.cart_row(code)
        if row and row.get("rrp"):
            offers.append((self.src(row), row["rrp"], row.get("rrp_currency"),
                           self.cart_why(row, row.get("rrp_label") or "Sugg. Retail")))
        for src, value, cur, where in offers:
            if iso_currency(cur) == "AUD":
                return value, src, f"brand RRP A${value:g} ({where})"
        seen = [f"the brand's RRP is {iso_currency(cur) or 'in an unknown currency'} {value:g} ({where}), not an AUD "
                "price" for _, value, cur, where in offers] + ([line["rrp_note"]] if line and line.get("rrp_note") else [])
        return None, NEEDED, NO_RRP + (f"; {'; '.join(seen)}" if seen else "")

    # ---- made in / composition ---------------------------------------------
    def made_in_of(self, p):
        if p["made_in"]:
            return p["made_in"], f"{p['title']}: custom.made_in"
        if p["countries"] and len(p["countries"]) == 1:
            iso = next(iter(p["countries"]))
            name = self.b["country_names"].get(iso)
            if name:
                return name, f"{p['title']}: Variant Country of Origin {iso} on every variant"
        return None, None

    def made_in(self, code, product=None):
        if product is not None:
            v, why = self.made_in_of(product)
            if v:
                return v, "catalog", why
        sib = next(((v, f"same style+fabric {why}") for p in self.siblings(code, "fabric")
                    for v, why in [self.made_in_of(p)] if v), None)
        row = self.cart_row(code)
        if row and row["made_in"]:
            return self._cart_or_agreed(row, row["made_in"], f"Made In '{row['made_in_raw']}'", sib)
        if sib:
            return sib[0], "catalog", sib[1]
        return self.b["unknown"], "guess", "made-in not known for this style"

    def composition(self, code):
        sib = next(((m.group(1).strip(), f"same style+fabric {p['title']} description")
                    for p in self.siblings(code, "fabric")
                    for m in [re.search(r"Composition:\s*([^<\n]+)", p["body"] or "")] if m), None)
        row = self.cart_row(code)
        if row and row["materials"]:
            return self._cart_or_agreed(row, row["materials"], "Materials", sib)
        if sib:
            return sib[0], "catalog", sib[1]
        return self.b["unknown"], "guess", "no composition source (no linesheet supplied)"

    def _cart_or_agreed(self, row, value, what, sib):
        """The cart's value; green only when the live same style+fabric says the same.
        Cart text is supplier text bound for Body HTML: a value holding '<' or '>' is
        markup, so it is not used and the cell is red."""
        if "<" in value or ">" in value:
            return self.b["unknown"], "guess", self.cart_why(row, f"{what} '{value}' holds '<' or '>' "
                                                                  "(markup, not text); not used, retype it")
        if sib and " ".join(html.unescape(sib[0]).split()).casefold() == " ".join(value.split()).casefold():
            return sib[0], "catalog", f"{sib[1]}; " + self.cart_why(row, f"{what} agrees")
        return value, self.src(row), self.cart_why(row, what) + (f"; {sib[1]} says '{sib[0]}'" if sib else "")

    # ---- SKU ----------------------------------------------------------------
    def next_sku(self, gender=None):
        """The next free SKU for a new variant of a product of `gender` (its Type's MEN/WOMEN/UNISEX), by the
        brand's prefix for the run's season (brand.sku_prefix): each prefix counts on from the catalog's highest."""
        prefix, how = sku_prefix(self.b, gender)
        if prefix is None:
            raise ValueError(how)
        width = self.b["sku_digits"]
        n = self._next_sku.get(prefix)
        if n is None:
            n = self.cat.max_sku_number(prefix) + 1
        while True:
            sku = f"{prefix}{n:0{width}d}"
            n += 1
            if sku not in self.cat.skus and sku not in self.used_skus:
                self._next_sku[prefix] = n
                self.used_skus.add(sku)
                self.prefixes[(prefix, prefix_gender(self.b, gender))] += 1
                mark, note = prefix_mark(self.b)
                return sku, mark, f"next free {prefix} number after the catalog's highest; {how}" + (
                    f": {note}" if note else "")

    # ---- fixed text ---------------------------------------------------------
    def title_tag(self, title):
        return fill_text(self.b, "title_tag", vendor=self.b["vendor"], title=title)

    def body_html(self, code, composition, made_in, composition_is_html=False):
        """Fill the brand's Body HTML template. Text is escaped; a composition read out
        of a live product's Body HTML (source catalog) is already HTML and is not."""
        comp = composition if composition_is_html else html.escape(str(composition), quote=False)
        return fill_text(self.b, "body_html", code=html.escape(str(code), quote=False), composition=comp,
                         made_in=html.escape(str(made_in), quote=False))

    def handle_taken(self, title):
        return slug(title) in self.cat.handles


def share(n, tot, blank):
    """'2 of 3 product(s)', with the blank ones named: '3 of 4 product(s), 1 blank'."""
    return f"{n} of {tot} product(s)" + (f", {blank} blank" if blank else "")


TITLE_MATCH_MIN = 3   # type_backed_only: live products titled with the class that a Type needs; one or two is no backing


def class_words(product_class):
    """The product class as printed, the words a live title is searched for: 'LS POLO' -> ['LS POLO']. Never its last
    word alone: 'T-SHIRT' for an LS T-SHIRT would take the short-sleeve T-shirts' Type."""
    words = " ".join((product_class or "").split())
    return [words] if words else []


def season_rank(season):
    """'S/S 27' -> (27, 0), 'F/W 27' -> (27, 1); anything else sorts first."""
    m = re.fullmatch(r"(S/S|F/W) (\d{2})", str(season or "").strip())
    return (int(m.group(2)), 0 if m.group(1) == "S/S" else 1) if m else (-1, -1)


def tidy_colour(desc):
    """'Off white' -> 'Off White', 'Berry/ Clear White' -> 'Berry/Clear White'."""
    t = re.sub(r"\s*/\s*", "/", re.sub(r"\s+", " ", str(desc or "").strip()))
    return re.sub(r"(^|[\s/-])(\w)", lambda m: m.group(1) + m.group(2).upper(), t)


def _created(p):
    return p.get("created_key", 0)
