"""Sizes the store does not use. A brand that prints a second scale on some lines (an EU thirds sneaker: 37⅓) maps it
per order gender through size_scale, only on lines printing one of its marks; any ordered size that is in no size
system, or on no live product of the brand, is shaded amber and named in a WARN (Balmain's 'T.36' minted 124 SKUs
with every Check unchanged). Proved through service.draft, with the Checks."""
import csv

import pytest

from oc import brand as brandm
from oc import catalog as catm
from oc import complete, poxlsx, reconcile, service
from oc.draft import UNKNOWN_SIZE_CHECK
from oc.resolve import UNKNOWN_SIZE
from test_oc_tool import BRAND, CAT_COLS, _hist, _tags, _variant

SCALE = {"when": ["⅓", "⅔"],
         "WOMEN": {"36": "5", "36⅔": "5.5", "37⅓": "6", "38": "6.5"},
         "MEN": {"40": "7", "41⅓": "8", "42": "8.5"}}
LIVE = (("1", "Old Runner in Black", "MEN SHOES SNEAKERS", "ZZ0300 B1", ["7", "8", "8.5"]),
        ("2", "Low Runner in Black", "WOMEN SHOES SNEAKERS", "ZZ0301 B1", ["5", "6", "6.5"]),
        ("3", "Court in White", "MEN SHOES SNEAKERS", "ZZ0302 W1", ["40", "41", "42"]),
        ("4", "Coat in Black", "WOMEN CLOTHING COATS", "ZZ0303 B1", ["36", "38"]))


def _catalog(tmp_path):
    rows = []
    for pid, title, ptype, code, sizes in LIVE:
        for i, size in enumerate(sizes):
            rows.append(_variant(pid, title, ptype, "Active", code, "BLACK", size, f"ZXFW26{pid}{i}", "500.00",
                                 "500.00", "150.00", i == 0))
    p = tmp_path / "catalog.csv"
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CAT_COLS)
        w.writeheader()
        w.writerows(rows)
    return str(p)


def _docs(sizes, style="ZZ0900", gender=None, pclass="SNEAKERS"):
    qty = sum(sizes.values())
    return [dict(doc="D1", collection="TEST", gender=None, total_qty=qty, net=100.0 * qty, currency="EUR", label=None,
                 lines=[dict(line_no=1, style=style, fabric=None, colour="B1", product_class=pclass, gender=gender,
                             sizes=sizes, qty=qty, price=100.0, line_value=100.0 * qty)])]


def _brand(scale=SCALE, **kw):
    b = dict(BRAND, default_gender="WOMEN", **kw)
    b["size_scale"] = brandm._size_scale(scale, "test") if scale else None
    return b


def _draft(tmp_path, monkeypatch, docs, brand):
    cat = _catalog(tmp_path)
    monkeypatch.setattr(service, "read_oc", lambda *a, **k: (docs, [], None))
    po, review, checks = service.draft(str(tmp_path / "oc.pdf"), cat, brand)
    rows = []
    if po is not None:
        out = tmp_path / "po.xlsx"
        out.write_bytes(po)
        rows = poxlsx.read_po(str(out))[1]
    return rows, review.to_dict("records"), {c["Check"]: c for c in checks}, cat


def _sizes(rows):
    return {(r["Option2 Value"], r["Order Qty"]) for r in rows if r["Order Qty"]}


def _size_cells(review):
    return {x["Value"]: x for x in review if x["Column"] == "Option2 Value"}


@pytest.mark.parametrize("gender, printed, want", [
    (None, {"36": 1, "37⅓": 2, "38": 1}, {("5", 1), ("6", 2), ("6.5", 1)}),
    ("MEN", {"40": 1, "41⅓": 2, "42": 1}, {("7", 1), ("8", 2), ("8.5", 1)}),
], ids=["default WOMEN", "printed MEN"])
def test_a_thirds_line_takes_its_order_genders_us_sizes(tmp_path, monkeypatch, gender, printed, want):
    rows, review, c, _ = _draft(tmp_path, monkeypatch, _docs(printed, gender=gender), _brand())
    assert _sizes(rows) == want
    assert c["Qty per code+size equals the OC"]["Result"] == "PASS"
    assert UNKNOWN_SIZE_CHECK not in c
    cells = _size_cells(review)
    third = "6" if gender is None else "8"
    assert cells[third]["Colour"] == "amber" and "by the brand's size_scale for" in cells[third]["Why"]
    assert ("printed 37⅓" if gender is None else "printed 41⅓") in cells[third]["Why"]


def test_a_whole_eu_line_keeps_its_printed_sizes(tmp_path, monkeypatch):
    rows, _, c, _ = _draft(tmp_path, monkeypatch, _docs({"40": 1, "41": 2}, gender="MEN"), _brand())
    assert _sizes(rows) == {("40", 1), ("41", 2)}
    assert UNKNOWN_SIZE_CHECK not in c


def test_a_merge_line_lands_on_the_live_us_variants(tmp_path, monkeypatch):
    rows, _, c, cat = _draft(tmp_path, monkeypatch, _docs({"40": 1, "41⅓": 2}, style="ZZ0300", gender="MEN"),
                             _brand())
    assert {(r["Command"], r["Option2 Value"], r["Order Qty"], r["Variant SKU"]) for r in rows if r["Order Qty"]} == \
        {("MERGE", "7", 1, "ZXFW2610"), ("MERGE", "8", 2, "ZXFW2611")}
    assert c["Qty per code+size equals the OC"]["Result"] == "PASS" and UNKNOWN_SIZE_CHECK not in c


def test_complete_and_reconcile_read_the_scaled_names(tmp_path, monkeypatch):
    docs, brand = _docs({"36": 1, "37⅓": 2}), _brand()
    cat_rows, _, _, cat_path = _draft(tmp_path, monkeypatch, docs, brand)
    path = str(tmp_path / "po.xlsx")
    done = {c["Check"]: c for c in complete.run(path, docs, brand, catm.load(cat_path), _hist(), _tags(),
                                                str(tmp_path / "done.xlsx"))}
    assert done["Qty per code+size equals the OC"]["Result"] == "PASS", done["Qty per code+size equals the OC"]
    res = reconcile.compare(cat_rows, cat_rows, docs, brand=brand)
    assert res["hand_qty_mismatch"] == [] and res["draft_qty_mismatch"] == []


@pytest.mark.parametrize("brand_kw, sizes, style, why", [
    (dict(scale=None), {"36": 1, "37⅓": 2}, "ZZ0900", "no live product of the brand carries it"),
    (dict(), {"T.40": 1}, "ZZ0303", "no live product of the brand carries it"),
    (dict(), {"35.5": 1}, "ZZ0900", "no live product of the brand carries it"),
], ids=["thirds with no size_scale (NEW)", "prefixed name on a live product (MERGE)", "a number the brand never sold"])
def test_a_size_the_store_does_not_use_is_amber_and_named(tmp_path, monkeypatch, brand_kw, sizes, style, why):
    bad = next(s for s in sizes if s not in ("36",))
    rows, review, c, _ = _draft(tmp_path, monkeypatch, _docs(sizes, style=style), _brand(**brand_kw))
    assert rows, "a WARN never stops the draft"
    assert c[UNKNOWN_SIZE_CHECK]["Result"] == "WARN"
    assert f"{style} B1 {bad} on " in c[UNKNOWN_SIZE_CHECK]["Detail"]
    cell = _size_cells(review)[bad]
    assert cell["Source"] == UNKNOWN_SIZE and cell["Colour"] == "amber" and why in cell["Why"]
    assert _size_cells(review)["36"]["Source"] != UNKNOWN_SIZE if "36" in sizes else True


def test_a_new_size_the_brand_uses_elsewhere_passes(tmp_path, monkeypatch):
    rows, review, c, _ = _draft(tmp_path, monkeypatch, _docs({"40": 1}, style="ZZ0303", pclass="COAT"), _brand())
    assert ("40", 1) in _sizes(rows) and UNKNOWN_SIZE_CHECK not in c
    cell = _size_cells(review)["40"]
    assert (cell["Source"], cell["Colour"]) == ("OC", "green")


@pytest.mark.parametrize("bad", [
    {"MEN": {"40": "7"}},
    {"when": "⅓", "MEN": {"40": "7"}},
    {"when": ["⅓"]},
    {"when": ["⅓"], "KIDS": {"30": "12"}},
    {"when": ["⅓"], "MEN": {}},
    {"when": ["⅓"], "MEN": ["40"]},
], ids=["no when", "when not a list", "no gender map", "unknown gender", "empty map", "map not a table"])
def test_a_malformed_size_scale_is_refused_by_name(bad):
    with pytest.raises(brandm.BrandError, match="size_scale"):
        brandm._size_scale(bad, "x.yaml")


def test_size_scale_normalises_names():
    got = brandm._size_scale({"when": [" ⅓ "], "WOMEN": {"05": 5, "37⅓": "6"}}, "x")
    assert got == {"when": ["⅓"], "maps": {"WOMEN": {"5": "5", "37⅓": "6"}}}


def test_a_config_file_size_scale_reaches_the_draft_normalised():
    text = "\n".join(["vendor: X", "adapter: ai", "sku_prefix: {S/S: XS}", "cost_multiplier: 1.5",
                      "cost_currency: EUR", "margin_floor: 2.5", "oc_supplier: [X Ltd]", "join_key: '{style} {colour}'",
                      "size_scale: {when: ['⅓'], WOMEN: {'05': 5, '37⅓': '6'}}"])
    assert brandm.from_text(text, "x.yaml", "x")["size_scale"] == {"when": ["⅓"], "maps": {"WOMEN": {"5": "5", "37⅓": "6"}}}


@pytest.mark.parametrize("name", ["T.42", "39/40", "SM"])
def test_a_name_in_no_size_system_the_brand_already_carries_passes(tmp_path, monkeypatch, name):
    """The store uses SM/ML, 39/40, C1, 25H, ONE on 315 live variants: such a name alone is no sign of trouble."""
    global LIVE
    keep = LIVE
    LIVE = LIVE + (("5", "Pant in Black", "WOMEN CLOTHING PANTS", "ZZ0304 B1", [name]),)
    try:
        _, review, c, _ = _draft(tmp_path, monkeypatch, _docs({name: 1}, pclass="PANTS"), _brand())
    finally:
        LIVE = keep
    assert UNKNOWN_SIZE_CHECK not in c
    assert (_size_cells(review)[name]["Source"], _size_cells(review)[name]["Colour"]) == ("OC", "green")


@pytest.mark.parametrize("size, warned", [("T.36", True), ("37⅓", True), ("38", False), ("M", False)])
def test_a_first_season_brand_falls_back_to_the_size_system_test(tmp_path, monkeypatch, size, warned):
    global LIVE
    keep = LIVE
    LIVE = (("9", "Placeholder", "WOMEN CLOTHING COATS", "ZZ0999 B1", [""]),)   # live, but no size name yet
    try:
        rows, review, c, _ = _draft(tmp_path, monkeypatch, _docs({size: 1}), _brand(scale=None))
    finally:
        LIVE = keep
    assert (UNKNOWN_SIZE_CHECK in c) == warned
    cell = _size_cells(review)[size]
    assert (cell["Source"] == UNKNOWN_SIZE) == warned
    if warned:
        assert "no live product of the brand carries a size name, and it is in no size system" in cell["Why"]


def test_a_scaled_size_keeps_its_printed_ean(tmp_path, monkeypatch):
    docs = _docs({"36": 1, "37⅓": 2})
    docs[0]["lines"][0]["ean"] = {"36": "0000000000017", "37⅓": "0000000000024"}
    rows, _, _, _ = _draft(tmp_path, monkeypatch, docs, _brand())
    gtin = "Variant Metafield: Variant.gtin [single_line_text_field]"
    assert {(r["Option2 Value"], str(r[gtin])) for r in rows if r["Order Qty"]} == \
        {("5", "0000000000017"), ("6", "0000000000024")}
