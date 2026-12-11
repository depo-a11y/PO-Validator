import delivery_gate as dg

PO_CSV = "SKU,Barcode,Supplier SKU,Quantity,Cost,Tax\nAB001,,X1,4,47.68,\nAB002,,X2,2,241.38,\nAB003,,X2,1,241.38,\n"
PO_QTY = {"AB001": 4, "AB002": 2, "AB003": 1}

UPDATE_ROWS = [
    ["Priority", "Freight Forwarder", "Status", "Delivery ", "PF #", "PF Total Qty", "PF Value", "Currency",
     "BRANDS", "PF No", "Invoice No", "Total Qty", " INV Value ", "Packing Details", "No of Boxes"],
    ["", "DHL", "", "1D", "", "", "", "AUD", "Diesel", "26654", "0046171", "118", "10,073.40", "", "6"],
    ["", "DHL", "", "1D", "", "", "", "USD", "Adidas", "900001", "900001", "7", "1,250.00", "", "2"],
]

SHEET_ROWS = [
    ["Handle", "Title", "Variant SKU", "Order Qty", "1D", "Value"],
    ["", "Cap", "AB001", "4", "4", "128"],
    ["", "Cargo", "AB002", "2", "2", "324"],
    ["", "Cargo", "AB003", "1", "1", "162"],
    ["", "Cargo", "AB004", "1", "", ""],
]


def test_read_po_csv_sums_and_strips_bom():
    assert dg.read_po_csv("﻿" + PO_CSV) == PO_QTY


def test_delivery_update_pass():
    c = dg.check_delivery_update(UPDATE_ROWS, "900001", "1D", 7, "Adidas", 1250)
    assert c.status == dg.PASS, c.problems


def test_delivery_update_missing_row_blocks():
    c = dg.check_delivery_update(UPDATE_ROWS, "900002", "1D", 7)
    assert c.status == dg.BLOCK and "No row has invoice 900002" in c.problems[0]


def test_delivery_update_wrong_qty_value_tranche_block():
    c = dg.check_delivery_update(UPDATE_ROWS, "900001", "2D", 8, invoice_value=1300)
    assert c.status == dg.BLOCK
    assert len(c.problems) == 3


def test_delivery_update_invoice_with_leading_zero_and_brand_label_note():
    c = dg.check_delivery_update(UPDATE_ROWS, "46171", "1D", 118, "Diesel")
    assert c.status == dg.PASS
    c = dg.check_delivery_update(UPDATE_ROWS, "900001", "1D", 7, "Y-3")
    assert c.status == dg.PASS and any("does not block" in d for d in c.details)


def test_delivery_update_duplicate_rows_block():
    rows = UPDATE_ROWS + [UPDATE_ROWS[2]]
    assert dg.check_delivery_update(rows, "900001", "1D", 7).status == dg.BLOCK


def test_files_classified_by_name_and_number():
    names = ["2026-12-11-brand-1D-Invoice 900001.pdf", "2026-12-11-brand-1D-3646084086.pdf",
             "2026-12-11-brand-1D-AU_5038237573.pdf", "2026-12-11-brand-po-shopify_purchase_order.csv",
             "2026-12-10-brand-draft-po-README.md"]
    inv, sup = dg.classify_files(names, "900001")
    assert inv == [names[0]] and sup == names[1:3]
    inv, sup = dg.classify_files(["INVOICE_LSE-2026-1340_AU500406.pdf", "PACKING_LIST_LSE-2026-1340_AU500406.pdf"], "x")
    assert len(inv) == 1 and len(sup) == 1


def test_files_check_blocks_on_missing_folder_or_docs():
    assert dg.check_delivery_files(False, [], "1", "SS27/A/Delivery/1D").status == dg.BLOCK
    c = dg.check_delivery_files(True, ["Invoice 900001.pdf"], "900001", "p")
    assert c.status == dg.BLOCK and "packing list" in c.problems[0]
    c = dg.check_delivery_files(True, ["shopify_purchase_order.csv"], "900001", "p")
    assert len(c.problems) == 2
    assert dg.check_delivery_files(True, ["Invoice 900001.pdf", "Packing list.pdf"], "900001", "p").status == dg.PASS


def test_delivery_sheet_pass_and_mismatch():
    assert dg.check_delivery_sheet("A SS27 Delivery", SHEET_ROWS, "1D", PO_QTY).status == dg.PASS
    c = dg.check_delivery_sheet("A SS27 Delivery", SHEET_ROWS, "1D", {**PO_QTY, "AB004": 1})
    assert c.status == dg.BLOCK and "AB004: sheet blank, PO 1" in c.details


def test_delivery_sheet_missing_column_or_empty():
    assert "no '2D' column" in dg.check_delivery_sheet("S", SHEET_ROWS, "2D", PO_QTY).problems[0]
    empty = [r[:4] + ["", ""] for r in SHEET_ROWS[1:]]
    assert "is empty" in dg.check_delivery_sheet("S", [SHEET_ROWS[0]] + empty, "1D", PO_QTY).problems[0]
    assert dg.check_delivery_sheet(None, None, "1D", PO_QTY).status == dg.BLOCK


def test_pick_brand_folder():
    fs = [{"id": "1", "name": "Adidas (PO)"}, {"id": "2", "name": "AMIRI"}, {"id": "3", "name": "Ami Paris"}]
    assert dg.pick_brand_folder(fs, "Adidas")[0]["id"] == "1"
    assert dg.pick_brand_folder(fs, "amiri")[0]["id"] == "2"
    assert dg.pick_brand_folder(fs, "Ami")[0] is None


class FakeGoogle:
    """Drive tree: root/SS27/Adidas (PO)/Delivery/{1D/, Adidas SS27 Delivery}."""
    F, S = dg.FOLDER_MIME, dg.SHEET_MIME

    def __init__(self, tranche_files=("Invoice 900001.pdf", "DN 3646084086.pdf"), sheet=SHEET_ROWS, update=UPDATE_ROWS):
        self.tree = {
            "root": [{"id": "ss27", "name": "SS27", "mimeType": self.F}],
            "ss27": [{"id": "ad", "name": "Adidas (PO)", "mimeType": self.F}],
            "ad": [{"id": "del", "name": "Delivery", "mimeType": self.F}],
            "del": [{"id": "1d", "name": "1D", "mimeType": self.F},
                    {"id": "bs", "name": "Adidas SS27 Delivery", "mimeType": self.S}],
            "1d": [{"id": n, "name": n, "mimeType": "application/pdf"} for n in tranche_files],
        }
        self.sheets = {"bs": {"Sheet1": sheet}, dg.DEFAULT_DELIVERY_UPDATE_SHEET_ID: {"FW26": [], "SS27": update}}

    def children(self, parent, mime=None):
        return [f for f in self.tree.get(parent, []) if not mime or f["mimeType"] == mime]

    def sheet_tabs(self, sid):
        return list(self.sheets[sid])

    def values(self, sid, tab):
        return self.sheets[sid][tab]


CFG = {"DRIVE_SEASON_FOLDER_ID": "root"}


def test_run_gate_all_pass():
    r = dg.run_gate(FakeGoogle(), CFG, PO_QTY, "900001", "Adidas", "SS27", "1D", 1250)
    assert r.passed, r.report()
    assert r.report().startswith("PASS")


def test_run_gate_missing_tranche_folder_blocks():
    g = FakeGoogle()
    g.tree["del"] = g.tree["del"][1:]
    r = dg.run_gate(g, CFG, PO_QTY, "900001", "Adidas", "SS27", "1D")
    assert not r.passed and "does not exist" in r.report()


def test_run_gate_unreadable_sheet_blocks():
    class Broken(FakeGoogle):
        def sheet_tabs(self, sid):
            raise PermissionError("403")
    r = dg.run_gate(Broken(), CFG, PO_QTY, "900001", "Adidas", "SS27", "1D")
    status = {c.name: c.status for c in r.checks}
    assert not r.passed and status["Delivery update"] == status["Delivery sheet"] == dg.BLOCK


def test_cli_exit_codes(tmp_path, capsys):
    p = tmp_path / "po.csv"
    p.write_text(PO_CSV)
    args = ["--po-csv", str(p), "--invoice", "900001", "--brand", "Adidas", "--season", "SS27", "--tranche", "1D"]
    assert dg.main(args, cfg=CFG, google=FakeGoogle()) == 0
    assert dg.main(args, cfg=CFG, google=FakeGoogle(tranche_files=())) == 1
    assert "BLOCKED" in capsys.readouterr().out
    assert dg.main(args, cfg={}, google=None) == 1


def test_invoice_numbers_fold_zeros_per_digit_run_like_the_tracker():
    assert dg.norm_invoice("2026/31/0017210") == dg.norm_invoice("2026/31/17210")
    assert dg.norm_invoice("0046171") == dg.norm_invoice("46171")


def test_delivery_update_header_on_row_2_and_season_prefixed_tranche():
    rows = [["SS25 deliveries"], UPDATE_ROWS[0], ["", "", "", "FW26 1D", "", "", "", "USD", "Represent",
                                                  "", "R-0012", "5", "500"]]
    assert dg.check_delivery_update(rows, "R-12", "1D", 5).status == dg.PASS


def test_delivery_update_several_invoices_sum_to_the_po():
    rows = UPDATE_ROWS + [["", "", "", "1D", "", "", "", "JPY", "Sacai", "", "00581642", "3", "1000"]]
    rows[2] = ["", "", "", "1D", "", "", "", "JPY", "Sacai", "", "00581641", "4", "2000"]
    assert dg.check_delivery_update(rows, "581641, 581642", "1D", 7, invoice_value=3000).status == dg.PASS
    c = dg.check_delivery_update(rows, ["581641", "581699"], "1D", 7)
    assert c.status == dg.BLOCK and "581699" in c.problems[0]


def test_delivery_update_duplicate_used_header_blocks_but_unused_duplicate_does_not():
    hdr = UPDATE_ROWS[0] + ["Status"]
    assert dg.check_delivery_update([hdr] + UPDATE_ROWS[1:], "900001", "1D", 7).status == dg.PASS
    hdr = UPDATE_ROWS[0] + ["Total Qty"]
    assert "more than one" in dg.check_delivery_update([hdr] + UPDATE_ROWS[1:], "900001", "1D", 7).problems[0]


def test_delivery_sheet_prefers_the_invoice_column_beside_the_delivered_one():
    hdr = ["Variant SKU", "1D", "1D - MM 19961"]
    rows = [hdr, ["AB001", "", "4"], ["AB002", "", "2"], ["AB003", "", "1"]]
    assert dg.check_delivery_sheet("MM", rows, "1D", PO_QTY, ["2026/31/0019961"]).status == dg.PASS
    assert dg.check_delivery_sheet("MM", rows, "1D", PO_QTY, ["999999"]).status == dg.BLOCK
