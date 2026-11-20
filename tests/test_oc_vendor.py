"""A run reads only its brand's products from the catalog export, so one export of the whole store serves every brand,
and an export that holds no live product of the brand is refused (register row oc-tool-catalog-vendor-guard: a held
brand drafted against the Margiela + MM6 export came out all NEW beside its live products, and the season box offered
another brand's seasons). Invented vendors, codes and SKUs only."""
import copy
import csv
import io
import types

import openpyxl
import pytest
from streamlit.testing.v1 import AppTest

import test_oc_service as ts
import test_oc_tool as base
from oc import brand as brandm, catalog as catm, cli, poxlsx, service

BRAND = "ZZ BRAND"
SNEAKERS = "MEN SHOES SNEAKERS"
WHOLE_STORE_ONLY = "OC catalog: whole store"
VENDOR_CHECK = "Catalog export holds the brand's live products"


def _cfg(vendor=BRAND, season="F/W 99"):   # a season both a brand-only and a whole-store export offer
    b = {k: v for k, v in base.BRAND.items() if k != "season"}
    b.update(vendor=vendor, sku_prefix={"S/S": "ZQSS", "F/W": "ZQFW"}, _name="zz", _path="test config")
    return brandm.with_season(b, season)


def _product(pid, title, code, colour, sizes, skus, season, vendor=BRAND, status="Active", ptype=SNEAKERS):
    rows = [base._variant(pid, title, ptype, status, code, colour, s, sku, "800.00", "800.00", "310.00", i == 0,
                          vendor=vendor) for i, (s, sku) in enumerate(zip(sizes, skus))]
    rows[0][catm.SEASON] = season
    return rows


def _brand_rows():
    """The brand's own products: a live sneaker the order re-buys, a live one of another style, an archived boot."""
    return (_product("1", "Replica Sneaker in White", "S99WS0001P0001 101", "WHITE", ["40", "41", "42"],
                     ["ZQFW98101", "ZQFW98102", "ZQFW98103"], "F/W 98")
            + _product("2", "Court Sneaker in Black", "S99WS0005P0005 900", "BLACK", ["41", "42"],
                       ["ZQFW98201", "ZQFW98202"], "F/W 98")
            + _product("3", "Old Boot in Black", "S99WS0009P0009 900", "BLACK", ["41"], ["ZQSS98301"], "S/S 98",
                       status="Archived", ptype="MEN SHOES BOOTS"))


def _other_rows():
    """The rest of the store: another house carrying both of the order's codes, a third whose products call colour
    900 red, in seasons the brand never had, and a product with no vendor and no SKU."""
    return (_product("11", "Stray Boot in Red", "S99WS0001P0001 900", "RED", ["39", "45"], ["QQFW99001", "QQFW99002"],
                     "S/S 97", vendor="QQ HOUSE")
            + _product("12", "Twin Sneaker in White", "S99WS0001P0001 101", "WHITE", ["44"], ["QQFW99011"], "S/S 97",
                       vendor="QQ HOUSE")
            + [r for i, code in enumerate(["S99WS0006P0006 900", "S99WS0007P0007 900", "S99WS0008P0008 900"])
               for r in _product(str(13 + i), f"Runner {i} in Red", code, "RED", ["43"], [f"YYFW99{i:03d}"], "F/W 99",
                                 vendor="YY ATELIER")]
            + _product("16", "Gift Card", "", "", ["OS"], [""], "", vendor="", ptype="GIFT CARD"))


def _write(tmp_path, name, rows):
    return base._write_catalog(tmp_path / name, rows, base.CAT_COLS)


def _brand_only(tmp_path):
    return _write(tmp_path, "brand.csv", _brand_rows())


def _whole_store(tmp_path, extra=()):
    rows = _other_rows()[:4] + _brand_rows()[:3] + _other_rows()[4:] + _brand_rows()[3:] + list(extra)
    return _write(tmp_path, "store.csv", rows)


@pytest.fixture
def oc_stub(monkeypatch):
    read = []
    monkeypatch.setattr(service, "adapter", lambda cfg: types.SimpleNamespace(
        parse_checked=lambda path: read.append(path) or base._docs()))
    return read


def _sheets(po):
    wb = openpyxl.load_workbook(io.BytesIO(po))
    return {ws.title: [[c.value for c in row] for row in ws.iter_rows()] for ws in wb.worksheets}


def _rows(po):
    head, *body = _sheets(po)["Sheet1"]
    return [dict(zip(head, r)) for r in body]


# ---- a whole-store export reads like one of the brand alone --------------------------------------------------------
def test_a_whole_store_catalog_drafts_exactly_like_a_brand_only_one(tmp_path, oc_stub):
    brand_po, brand_review, brand_checks = service.draft("oc.pdf", _brand_only(tmp_path), _cfg())
    store_po, store_review, store_checks = service.draft("oc.pdf", _whole_store(tmp_path), _cfg())
    assert brand_po is not None and store_po is not None, service.fails(store_checks)
    assert _sheets(store_po) == _sheets(brand_po)
    assert store_review.equals(brand_review) and store_checks == brand_checks
    by_code = {}
    for r in _rows(store_po):
        by_code.setdefault(r[poxlsx.CODE], set()).add((r["Command"], r["ID"]))
    assert by_code == {"S99WS0001P0001 101": {("MERGE", "1")}, "S99WS0001P0001 900": {("NEW", None)}}


def test_a_whole_store_catalog_offers_the_brands_seasons_only(tmp_path):
    store, own = catm.load(_whole_store(tmp_path), BRAND), catm.load(_brand_only(tmp_path), BRAND)
    assert store.offered_seasons() == own.offered_seasons() == ["F/W 99", "S/S 99", "F/W 98", "S/S 98"]
    assert catm.load(_whole_store(tmp_path), "QQ HOUSE").offered_seasons() == ["S/S 98", "F/W 97", "S/S 97"]


def test_a_code_another_vendors_product_carries_never_matches(tmp_path):
    cat = catm.load(_whole_store(tmp_path), BRAND)
    assert cat.match("S99WS0001P0001 900") == (None, "", [])
    assert cat.match("S99WS0001P0001 900", "-") == (None, "", [])
    for ignore in ("", "-"):
        p, note, cands = cat.match("S99WS0001P0001 101", ignore)
        assert (p["id"], note, [c["id"] for c in cands]) == ("1", "", ["1"])
    assert {p["vendor"] for p in cat.products.values()} == {BRAND}
    assert sorted(cat.products) == ["1", "2", "3"]
    assert [v["sku"] for v in cat.products["1"]["variants"]] == ["ZQFW98101", "ZQFW98102", "ZQFW98103"]


def test_a_product_whose_rows_carry_no_top_row_marker_is_still_read_by_its_vendor(tmp_path):
    rows = copy.deepcopy(_other_rows()[:4] + _brand_rows())
    for r in rows:
        r["Top Row"] = ""
    cat = catm.load(_write(tmp_path, "unmarked.csv", rows), BRAND)
    assert sorted(cat.products) == ["1", "2", "3"] and len(cat.products["1"]["variants"]) == 3


def test_every_sku_and_handle_in_the_export_is_taken_and_a_blank_one_is_not(tmp_path):
    cat = catm.load(_whole_store(tmp_path), BRAND)
    assert cat.skus == {"ZQFW98101", "ZQFW98102", "ZQFW98103", "ZQFW98201", "ZQFW98202", "ZQSS98301", "QQFW99001",
                        "QQFW99002", "QQFW99011", "YYFW99000", "YYFW99001", "YYFW99002"}
    assert cat.handles == {"replica-sneaker-in-white", "court-sneaker-in-black", "old-boot-in-black",
                           "stray-boot-in-red", "twin-sneaker-in-white", "runner-0-in-red", "runner-1-in-red",
                           "runner-2-in-red", "gift-card"}


def test_a_new_sku_skips_one_another_vendor_holds(tmp_path, oc_stub):
    taken = _product("21", "Loose Tee in Blue", "Q00QQ0021P0021 300", "BLUE", ["M"], ["ZQSS99001"], "S/S 97",
                     vendor="QQ HOUSE", ptype="MEN CLOTHING T-SHIRTS SHORT SLEEVE")
    po, _, checks = service.draft("oc.pdf", _whole_store(tmp_path, taken), _cfg(season="S/S 99"))
    assert po is not None, service.fails(checks)
    assert sorted(r["Variant SKU"] for r in _rows(po) if r["Variant SKU"].startswith("ZQSS")) == [
        "ZQSS99002", "ZQSS99003", "ZQSS99004", "ZQSS99005"]


def test_a_new_title_whose_handle_another_vendor_holds_fails(tmp_path, oc_stub):
    po, _, checks = service.draft("oc.pdf", _whole_store(tmp_path), _cfg())
    (title,) = {r["Title"] for r in _rows(po) if r["Command"] == "NEW"}
    clash = _product("22", title, "Q00QQ0022P0022 900", "BLACK", ["OS"], ["QQFW99022"], "S/S 97", vendor="QQ HOUSE")
    _, _, checks = service.draft("oc.pdf", _whole_store(tmp_path, clash), _cfg())
    (row,) = [c for c in checks if c["Check"] == "NEW title does not collide with a live handle"]
    assert row["Result"] == "FAIL" and title in row["Detail"]


def test_step_2_finds_a_new_sku_or_handle_another_vendor_holds(tmp_path):
    rows = (_product("31", "Replica Sneaker in Black", "Q00QQ0031P0031 900", "BLACK", ["OS"], ["ZXSS270941"],
                     "S/S 97", vendor="QQ HOUSE"))
    z, checks, _ = service.finalize(ts._full_po(tmp_path), ts._catalog(tmp_path, extra=rows), ts._cfg(), when=ts.WHEN)
    by = {c["Check"]: c for c in checks}
    assert z is None
    assert by["PU-new SKUs absent from the catalog"] == dict(Check="PU-new SKUs absent from the catalog",
                                                              Result="FAIL", Detail="2 SKUs, 1 in catalog")
    assert by["No PU-new title's handle is already live"]["Result"] == "FAIL"


# ---- one vendor's name inside another's: only the exact vendor is the brand's (review 2026-11-20-buyer-4 F3) ------
def _nested(tmp_path):
    """A house, its name with a line after it, and its name with a label before it: a brand beside its own lines,
    one name inside the other at either end, as a store holds them."""
    rows = []
    for i, vendor in enumerate(["ZQ ATELIER", "ZQ ATELIER NOIR", "NOIR ZQ ATELIER"], 1):
        rows += _product(str(70 + i), f"Atelier Coat {i} in Black", f"S99WZ007{i}P0007 900", "BLACK", ["48"],
                         [f"ZQFW9870{i}"], "F/W 98", vendor=vendor)
    return _write(tmp_path, "nested.csv", rows)


@pytest.mark.parametrize("vendor,want", [("ZQ ATELIER", ["71"]), ("ZQ ATELIER NOIR", ["72"]),
                                         ("NOIR ZQ ATELIER", ["73"])])
def test_a_vendor_whose_name_another_contains_reads_only_its_own_products(tmp_path, vendor, want):
    assert sorted(catm.load(_nested(tmp_path), vendor).products) == want


# ---- live means not archived: a vendor with Draft products only is the brand's (review 2026-11-20-buyer-4 F4) -----
def test_a_vendor_with_draft_products_only_is_live_and_one_with_archived_products_only_is_not(tmp_path):
    """A first-season brand whose products were imported as Draft still drafts; one with only archived products does
    not."""
    rows = (_product("81", "Draft Coat in Black", "S99WZ0081P0008 900", "BLACK", ["48"], ["ZQFW98801"], "F/W 98",
                     vendor="ZQ DRAFTS", status="Draft")
            + _product("82", "Old Coat in Black", "S99WZ0082P0008 900", "BLACK", ["48"], ["ZQFW98802"], "F/W 98",
                       vendor="ZQ ARCHIVE", status="Archived"))
    path = _write(tmp_path, "draft.csv", rows)
    assert sorted(catm.load(path, "ZQ DRAFTS").products) == ["81"]
    with pytest.raises(catm.VendorError):
        catm.load(path, "ZQ ARCHIVE")


# ---- no live product of the brand: refused, saying what to export ----------------------------------------------------
def _refusal(vendor, held=""):
    return (f"This catalog export holds no live product of {vendor}, the brand picked{held}. A draft from it would "
            f'make every line NEW, beside the brand\'s live products. Use this morning\'s "{WHOLE_STORE_ONLY}" export '
            "from Matrixify's All Jobs: it runs every night and holds every brand. If it is not there, ask Colwyn.")


def _other_brands(tmp_path):
    """Four other houses, a product with no vendor at all, and none of the brand's."""
    extra = [r for i, vendor in enumerate(["WW LABEL", "VV STUDIO"])
             for r in _product(str(41 + i), f"Plain Cap {i} in Navy", f"Q00QQ004{i}P0041 400", "NAVY", ["OS"],
                               [f"WWFW9904{i}"], "S/S 97", vendor=vendor, ptype="MEN ACCESSORIES HATS")]
    return _write(tmp_path, "others.csv", _other_rows() + extra)


def test_a_draft_from_an_export_without_the_brand_is_refused_before_the_oc_is_read(tmp_path, oc_stub):
    po, review, checks = service.draft("oc.pdf", _other_brands(tmp_path), _cfg())
    assert po is None and review.empty and oc_stub == []
    assert checks[-1] == dict(Check=VENDOR_CHECK, Result="FAIL",
                              Detail=_refusal(BRAND, " (it holds QQ HOUSE, VV STUDIO, WW LABEL and others)"))


def test_an_export_of_the_brands_archived_products_only_is_refused(tmp_path, oc_stub):
    path = _write(tmp_path, "archived.csv", _brand_rows()[5:])
    po, _, checks = service.draft("oc.pdf", path, _cfg())
    assert po is None and oc_stub == [] and checks[-1]["Detail"] == _refusal(BRAND)
    with pytest.raises(catm.VendorError):
        catm.load(path, BRAND)
    assert catm.load(path).products   # read for every vendor, nothing is refused


def test_three_other_vendors_are_all_named(tmp_path):
    with pytest.raises(catm.VendorError) as e:
        catm.load(_whole_store(tmp_path), "AB HOUSE")
    assert str(e.value) == _refusal("AB HOUSE", " (it holds QQ HOUSE, YY ATELIER, ZZ BRAND)")


def test_step_2_refuses_an_export_without_the_brand_before_the_po_is_read(tmp_path):
    z, checks, errors = service.finalize(str(tmp_path / "no-po.xlsx"), _other_brands(tmp_path), _cfg(), when=ts.WHEN)
    assert z is None and errors.empty
    assert checks == [dict(Check=VENDOR_CHECK, Result="FAIL",
                           Detail=_refusal(BRAND, " (it holds QQ HOUSE, VV STUDIO, WW LABEL and others)"))]


def _cli_cfg(tmp_path, vendor=BRAND):
    p = tmp_path / "zz.yaml"
    p.write_text(f"vendor: {vendor}\nadapter: otb\noc_label: MM\nsku_prefix: {{S/S: ZQSS, F/W: ZQFW}}\n"
                 "cost_multiplier: 1.5\ncost_currency: EUR\nmargin_floor: 2.5\n")
    return str(p)


@pytest.mark.parametrize("cmd", [
    ["draft", "--oc", "oc.pdf", "--season", "S/S 99", "--out", "d.xlsx"],
    ["complete", "--po", "po.xlsx", "--oc", "oc.pdf", "--season", "S/S 99", "--out", "c.xlsx"],
    ["finalize", "--po", "po.xlsx", "--out-prefix", "run-"],
])
def test_the_cli_refuses_an_export_without_the_brand(tmp_path, oc_stub, cmd):
    cat = _other_brands(tmp_path)
    with pytest.raises(SystemExit) as e:
        cli.main(cmd + ["--catalog", cat, "--brand", "zz", "--brand-config", _cli_cfg(tmp_path)])
    assert str(e.value) == "--catalog: " + _refusal(BRAND, " (it holds QQ HOUSE, VV STUDIO, WW LABEL and others)")
    assert oc_stub == []


def test_the_cli_says_an_export_misses_columns_and_does_not_crash(tmp_path, oc_stub):
    rows = list(csv.DictReader(open(_whole_store(tmp_path), encoding="utf-8-sig")))
    short = base._write_catalog(tmp_path / "short.csv", rows, [c for c in base.CAT_COLS if c != catm.SEASON])
    with pytest.raises(SystemExit) as e:
        cli.main(["draft", "--oc", "oc.pdf", "--season", "F/W 99", "--out", "d.xlsx", "--catalog", short, "--brand",
                  "zz", "--brand-config", _cli_cfg(tmp_path)])
    assert str(e.value).startswith(f"--catalog: catalog export is missing columns: '{catm.SEASON}' (Matrixify")
    assert oc_stub == []


def test_the_cli_drafts_the_brand_from_a_whole_store_export(tmp_path, oc_stub):
    out = tmp_path / "d.xlsx"
    cli.main(["draft", "--oc", "oc.pdf", "--season", "F/W 99", "--out", str(out), "--catalog", _whole_store(tmp_path),
              "--brand", "zz", "--brand-config", _cli_cfg(tmp_path)])
    assert {(r[poxlsx.CODE], r["Command"], r["ID"]) for r in _rows(out.read_bytes())} == {
        ("S99WS0001P0001 101", "MERGE", "1"), ("S99WS0001P0001 900", "NEW", None)}


# ---- a vendor is free text: case and spacing do not count ------------------------------------------------------------
@pytest.mark.parametrize("vendor", ["zz brand", "Zz Brand", " ZZ  BRAND ", "zz\tbrand"])
def test_the_brand_is_found_in_any_case_and_spacing(tmp_path, oc_stub, vendor):
    assert catm.vendor_key(vendor) == catm.vendor_key(BRAND) == "zz brand"
    po, _, checks = service.draft("oc.pdf", _whole_store(tmp_path), _cfg(vendor))
    assert po is not None, service.fails(checks)
    assert sorted(catm.load(_whole_store(tmp_path), vendor).products) == ["1", "2", "3"]


def test_an_export_that_spells_the_vendor_another_way_is_read_as_the_brand(tmp_path):
    rows = copy.deepcopy(_brand_rows())
    for r in rows:
        if r["Vendor"]:
            r["Vendor"] = " zz  Brand"
    cat = catm.load(_write(tmp_path, "spelt.csv", rows + _other_rows()), BRAND)
    assert sorted(cat.products) == ["1", "2", "3"]


def test_the_brand_wide_size_count_finds_the_brand_in_any_spacing(tmp_path, oc_stub, monkeypatch):
    """A printed size takes the name a clear majority of the brand's live products use (draft._live_size_names); a
    config vendor spelt with two spaces still counts them."""
    caps = [r for i in range(10) for r in _product(str(50 + i), f"Cap {i} in Black", f"Q00QQ00{50 + i}P0050 900",
                                                    "BLACK", ["OS"], [f"ZQFW98{500 + i}"], "F/W 98",
                                                    ptype="MEN ACCESSORIES HATS")]
    docs = base._docs()
    docs[0]["lines"][1]["sizes"] = {"OSFM": 4}
    monkeypatch.setattr(service, "adapter", lambda cfg: types.SimpleNamespace(parse_checked=lambda path: docs))
    po, _, checks = service.draft("oc.pdf", _write(tmp_path, "caps.csv", _brand_rows() + caps), _cfg("ZZ  BRAND"))
    assert po is not None, service.fails(checks)
    sizes = {r["Option2 Value"] for r in _rows(po) if r[poxlsx.CODE] == "S99WS0001P0001 900"}
    assert "OS" in sizes and "OSFM" not in sizes, sizes


# ---- the page --------------------------------------------------------------------------------------------------------
PAGE = base.os.path.join(base.os.path.dirname(base.os.path.dirname(base.os.path.abspath(base.__file__))), "pages",
                         "1_Order_confirmation_to_PO.py")
PAGE_YAML = ("adapter: otb\noc_label: MM\ncost_multiplier: 1.5\ncost_currency: EUR\nmargin_floor: 2.5\n"
             "sku_prefix: {S/S: ZQSS, F/W: ZQFW}\n")


def _page(tmp_path, monkeypatch, catalog, brands=(("zz", BRAND), ("qq", "QQ HOUSE"), ("ab", "AB HOUSE"))):
    d = tmp_path / "brands"
    d.mkdir()
    for name, vendor in brands:
        (d / f"{name}.local.yaml").write_text(f"vendor: {vendor}\n" + PAGE_YAML)
    monkeypatch.setenv("OC_BRAND_DIR", str(d))
    at = AppTest.from_file(PAGE, default_timeout=60)
    at.session_state["catalog"] = ("store.csv", open(catalog, "rb").read())
    at.run()
    assert not at.exception
    return at


def _pick(at, name):
    (box,) = [s for s in at.selectbox if s.label == "Brand"]
    box.select(f"{name} (on this computer)").run()
    assert not at.exception
    (season,) = [s for s in at.selectbox if s.label == "Season of this order"]
    return season


def test_the_season_box_offers_the_brands_seasons_from_a_whole_store_export(tmp_path, monkeypatch):
    at = _page(tmp_path, monkeypatch, _whole_store(tmp_path))
    (season,) = [s for s in at.selectbox if s.label == "Season of this order"]
    assert season.options == [] and season.disabled and not at.error   # no brand yet: nothing to offer, no error
    assert _pick(at, "zz").options == catm.load(_brand_only(tmp_path), BRAND).offered_seasons()
    assert not at.error
    assert _pick(at, "qq").options == ["S/S 98", "F/W 97", "S/S 97"]
    assert _pick(at, "zz").options == ["F/W 99", "S/S 99", "F/W 98", "S/S 98"]


def test_the_page_says_when_the_export_holds_no_live_product_of_the_brand(tmp_path, monkeypatch):
    at = _page(tmp_path, monkeypatch, _whole_store(tmp_path))
    season = _pick(at, "ab")
    assert season.options == [] and season.disabled
    assert [e.value for e in at.error] == [_refusal("AB HOUSE", " (it holds QQ HOUSE, YY ATELIER, ZZ BRAND)")]
    (build,) = [b for b in at.button if b.label == "Build draft PO"]
    assert build.disabled


@pytest.mark.parametrize("missing", [catm.AVAILABLE, "Variant Cost", catm.SEASON])
def test_the_season_box_names_a_missing_column_unless_it_is_the_season(tmp_path, monkeypatch, missing):
    """Review 2026-11-20-buyer-4 F5: the season box reads the export through the loader, so an export that misses a
    column the draft needs offers no season; the page says which column and its Matrixify group, as the draft did.
    An export with no season column is the no-season case, said as before."""
    rows = list(csv.DictReader(open(_whole_store(tmp_path), encoding="utf-8-sig")))
    short = base._write_catalog(tmp_path / "short.csv", rows, [c for c in base.CAT_COLS if c != missing])
    with pytest.raises(catm.CatalogError) as e:
        catm.load(short, BRAND)
    at = _page(tmp_path, monkeypatch, short)
    season = _pick(at, "zz")
    errors = [x.value for x in at.error]
    assert season.options == [] and season.disabled
    if missing == catm.SEASON:
        assert len(errors) == 1 and errors[0].startswith("This catalog export has no season in the store's spelling")
    else:
        assert errors == [str(e.value)] and f"'{missing}' (Matrixify Products export, " in errors[0]


def _edited(tmp_path):
    """A whole-store export opened and saved again in a spreadsheet app: it ends in a row of commas, with no ID."""
    rows = list(csv.DictReader(open(_whole_store(tmp_path), encoding="utf-8-sig")))
    return base._write_catalog(tmp_path / "edited.csv", rows + [dict.fromkeys(base.CAT_COLS, "")], base.CAT_COLS)


def test_an_export_with_a_row_with_no_product_id_says_it_was_changed_and_to_download_it_again(tmp_path):
    """Review 2026-11-20-buyer-9 F1: Matrixify always writes a product ID, so a row without one is a changed file."""
    with pytest.raises(catm.CatalogError) as e:
        catm.load(_edited(tmp_path), BRAND)
    assert str(e.value) == (
        "This catalog export has a row with no product ID, so the file was changed after Matrixify made it, for "
        "example opened and saved again in Excel or another spreadsheet app. Download the export again from "
        "Matrixify and keep it exactly as it downloads. If that is not possible, ask Colwyn.")


def test_the_season_box_says_an_export_with_a_row_with_no_product_id_was_changed(tmp_path, monkeypatch):
    """Review 2026-11-20-buyer-9 F1: the season box shows the loader's words for a row with no product ID, as the draft
    and the cli do, not that the export has no season."""
    edited = _edited(tmp_path)
    with pytest.raises(catm.CatalogError) as e:
        catm.load(edited, BRAND)
    at = _page(tmp_path, monkeypatch, edited)
    season = _pick(at, "zz")
    errors = [x.value for x in at.error]
    assert season.options == [] and season.disabled
    assert errors == [str(e.value)]
    assert "changed after Matrixify made it" in errors[0] and "keep it exactly as it downloads" in errors[0]


def test_the_catalog_box_names_the_whole_store_preset(tmp_path, monkeypatch):
    at = _page(tmp_path, monkeypatch, _whole_store(tmp_path))
    assert at.file_uploader(key="w_catalog").proto.help == (
        'This morning\'s "OC catalog: whole store" export from Matrixify\'s All Jobs: it runs every night and holds '
        "every brand. Make a fresh one (about 90 minutes) only after an import today. For Margiela or MM6, "
        '"OC catalog: Margiela + MM6" is faster, if it is in the list. If neither is there, ask Colwyn.')
