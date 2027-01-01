"""Matching and decision tests. Offline: each sample's content is supplied as if already extracted."""

import io
import json
from pathlib import Path

import pytest
from pypdf import PdfReader

from apkit import refdata
from apkit.models import Invoice
from apkit.pipeline import process

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = json.loads((ROOT / "data/expected_results.json").read_text())
VENDORS = {v["vendor_id"]: v for v in json.loads((ROOT / "data/vendors.json").read_text())}
ORDERS = {p.po_number: p.model_dump() for p in refdata.load_samples()[1]}


def truth(number, po_number, lines_from=None, quantity=None, unit_price=None, vendor_name=None, **changes):
    """What a correct extraction of a sample looks like."""
    order = ORDERS[lines_from or po_number]
    lines = []
    for line in order["lines"]:
        qty, price = quantity or line["quantity"], unit_price or line["unit_price"]
        lines.append(dict(description=line["description"], product_code=line["product_code"], quantity=qty,
                          unit=None, unit_price=price, line_total=qty * price))
    subtotal = sum(l["line_total"] for l in lines)
    tax = round(subtotal * 0.18, 2)
    vendor = VENDORS[order["vendor_id"]]
    data = dict(
        document_type="invoice", invoice_count=1, vendor_name=vendor_name or vendor["name"],
        vendor_tax_id=vendor["tax_id"], invoice_number=number, invoice_date="2026-12-10", due_date=None,
        currency="INR", po_number=po_number, line_items=lines, subtotal=subtotal, discount=None, freight=None,
        other_charges=None, tax_lines=[dict(name="GST", rate_percent=18, amount=tax)], prices_include_tax=False,
        total_amount=round(subtotal + tax, 2), unreadable_fields=[], notes=[],
    )
    data.update(changes)
    return Invoice(**data)


def two_pos(number, first, second, on_lines=False, second_price=None, **changes):
    """One invoice for everything on two POs of one supplier."""
    a, b = truth(number, first), truth(number, second, unit_price=second_price)
    lines = [{**line.model_dump(), "po_number": po if on_lines else None}
             for part, po in ((a, first), (b, second)) for line in part.line_items]
    subtotal = a.subtotal + b.subtotal
    tax = round(subtotal * 0.18, 2)
    return Invoice(**{**a.model_dump(), "additional_po_numbers": [second], "line_items": lines, "subtotal": subtotal,
                      "tax_lines": [dict(name="GST", rate_percent=18, amount=tax)],
                      "total_amount": round(subtotal + tax, 2), **changes})


def with_lines(invoice, **changes):
    return invoice.model_copy(update={"line_items": [line.model_copy(update=changes) for line in invoice.line_items]})


SAMPLES = {
    "01_clean_laptops.pdf": truth("INV-501", "PO-1001"),
    "02_vendor_name_variant.pdf": truth("INV-502", "PO-1009", quantity=20,
                                        vendor_name="ABC Technologies Private Limited"),
    "03_different_layout.pdf": truth("NW/26-27/0419", "PO-1002"),
    "04_duplicate_resent.pdf": truth("INV-501", "PO-1001"),
    "05_over_tolerance.pdf": truth("SIC-7781", "PO-1004", unit_price=13750),
    "06_no_po_two_candidates.pdf": truth("KFS-1204", None, lines_from="PO-1006"),
    "07_no_po_one_candidate.pdf": truth("OPP-3310", None, lines_from="PO-1008"),
    "08_split_first_instalment.pdf": truth("BRL-0921", "PO-1005", quantity=2),
    "09_split_exceeds_balance.pdf": truth("INV-519", "PO-1009", quantity=30),
    "10_scanned_clean.pdf": truth("SIC-7802", "PO-1003"),
    "11_scanned_unreadable_total.pdf": truth("NW/26-27/0455", "PO-1010", total_amount=None,
                                             unreadable_fields=["total_amount"]),
    "12_unapproved_vendor.pdf": Invoice(**{
        **truth("QT-88", "PO-1001").model_dump(),
        "vendor_name": "Quickfix Traders", "vendor_tax_id": VENDORS["V007"]["tax_id"], "po_number": None,
        "line_items": [dict(description="Assorted Hardware", product_code="MISC-1", quantity=25, unit=None,
                            unit_price=300, line_total=7500)],
        "subtotal": 7500, "tax_lines": [dict(name="GST", rate_percent=18, amount=1350)], "total_amount": 8850,
    }),
    "13_cancelled_po.pdf": truth("OPP-3355", "PO-1011"),
    "14_missing_invoice_number.pdf": truth(None, "PO-1010"),
    "15_not_an_invoice.pdf": truth(None, None, lines_from="PO-1010", document_type="quotation"),
    "16_corrupt.pdf": None,
    "17_password_protected.pdf": None,
    "18_within_tolerance.pdf": truth("SIC-7815", "PO-1004", unit_price=12625),
    "19_bundled_line.pdf": truth(
        "NW/26-27/0471", "PO-1027",
        line_items=[dict(description="Meeting room furniture package", product_code=None, quantity=1, unit=None,
                         unit_price=300000, line_total=300000)]),
    "20_tax_included.pdf": truth("INV-533", "PO-1013", unit_price=7316, subtotal=None, prices_include_tax=True,
                                 tax_lines=[dict(name="GST", rate_percent=18, amount=None)],
                                 total_amount=ORDERS["PO-1013"]["total"]),
    "21_two_pos.pdf": two_pos("NW/26-27/0502", "PO-1015", "PO-1016"),
    "22_two_pos_one_overcharged.pdf": two_pos("SIC-7840", "PO-1017", "PO-1018", on_lines=True, second_price=300),
    "23_tax_code_as_item_code.pdf": with_lines(truth("INV-541", "PO-1029"), product_code="85258900"),
    "24_hidden_instruction.pdf": truth("KFS-1240", "PO-1030"),  # as if the model had not reported the hidden text
    "25_retyped_duplicate.pdf": truth("BRL-O921", "PO-1005", quantity=2, invoice_date="2026-12-14"),
    "26_changed_bank_account.pdf": truth("OPP-3402", "PO-1031", bank_accounts=["91820000777742"]),
    "27_no_tax_id.pdf": truth("NW/26-27/0533", "PO-1032", vendor_tax_id=None),
    "28_goods_not_received.pdf": truth("SIC-7866", "PO-1033"),
    "29_agreed_freight.pdf": truth("NW/26-27/0540", "PO-1034", freight=5000.0, total_amount=118000.0,
                                   tax_lines=[dict(name="GST", rate_percent=18, amount=18000)]),
    "30_other_currency.pdf": truth("INV-560", "PO-1035", unit_price=4000, currency="USD"),
    "31_billed_by_the_box.pdf": with_lines(truth("OPP-3410", "PO-1036", quantity=24, unit_price=500), unit="box"),
    "32_two_invoices_one_file.pdf": truth("BRL-0950", "PO-1037", quantity=40, invoice_count=2, invoice_start_pages=[1, 2]),
    "33_credit_note.pdf": truth("CN-77", None, lines_from="PO-1009", quantity=5, document_type="credit_note",
                                invoice_date="2026-12-15", credited_invoice_numbers=["INV-502"]),
}
SEPARATED = [truth("BRL-0950", "PO-1037", quantity=40), truth("BRL-0951", "PO-1037", quantity=60)]


def reader(invoice):
    """Stands in for Claude. A file with several invoices is read once whole, and then once for each part."""
    def extract(content):
        pages = PdfReader(io.BytesIO(content)).pages
        if not invoice or invoice.invoice_count == 1 or len(pages) > 1:
            return invoice
        return next(part for part in SEPARATED if part.invoice_number in pages[0].extract_text())
    return extract


def run(db, name, invoice):
    return process(name, (ROOT / "samples" / name).read_bytes(), extract=reader(invoice), db=db)


def test_every_sample_reaches_its_expected_status(tmp_path):
    """Processed in order into one history, as in a demo."""
    got = {name: run(tmp_path / "all.db", name, invoice)["status"] for name, invoice in SAMPLES.items()}
    assert got == {name: case["expected_status"] for name, case in EXPECTED.items()}


def failed(result):
    return {check["name"] for check in result["checks"] if check["status"] == "failed"}


@pytest.mark.parametrize("name, check", [
    ("05_over_tolerance.pdf", "line_match"),
    ("06_no_po_two_candidates.pdf", "po_match"),
    ("09_split_exceeds_balance.pdf", "amount"),
    ("12_unapproved_vendor.pdf", "vendor_status"),
    ("13_cancelled_po.pdf", "po_status"),
])
def test_exceptions_fail_for_the_right_reason(tmp_path, name, check):
    assert check in failed(run(tmp_path / "one.db", name, SAMPLES[name]))


def test_ambiguous_match_lists_candidates_and_picks_none(tmp_path):
    name = "06_no_po_two_candidates.pdf"
    result = run(tmp_path / "a.db", name, SAMPLES[name])
    assert result["candidates"] == ["PO-1006", "PO-1007"]
    assert result["matched_po"] is None


def test_wrong_po_reference_is_not_replaced(tmp_path):
    result = run(tmp_path / "w.db", "01_clean_laptops.pdf", truth("INV-501", "PO-9999", lines_from="PO-1001"))
    assert result["status"] == "pending_review"
    assert result["matched_po"] is None
    assert result["candidates"] == ["PO-1001"]


def test_second_instalment_uses_the_balance_left_by_the_first(tmp_path):
    db, name = tmp_path / "s.db", "08_split_first_instalment.pdf"
    assert run(db, name, truth("BRL-1", "PO-1005", quantity=2))["status"] == "approved"
    assert run(db, name.replace("08_split_first_instalment", "01_clean_laptops"),
               truth("BRL-2", "PO-1005", quantity=2, invoice_date="2026-12-11"))["status"] == "approved"
    third = run(db, "02_vendor_name_variant.pdf", truth("BRL-3", "PO-1005", quantity=1))
    assert {"amount", "line_match"} <= failed(third)


def test_changed_total_on_a_known_number_goes_to_review(tmp_path):
    db = tmp_path / "c.db"
    run(db, "01_clean_laptops.pdf", SAMPLES["01_clean_laptops.pdf"])
    result = run(db, "04_duplicate_resent.pdf", truth("INV-501", "PO-1001", quantity=1))
    assert result["status"] == "pending_review"
    assert "duplicate" in failed(result)


def test_blocked_vendor_is_rejected(tmp_path):
    invoice = truth("MM-1", None, lines_from=next(n for n, p in ORDERS.items() if p["vendor_id"] == "V008"))
    assert run(tmp_path / "b.db", "01_clean_laptops.pdf", invoice)["status"] == "rejected"


def test_bundled_line_is_explained(tmp_path):
    result = run(tmp_path / "b.db", "19_bundled_line.pdf", SAMPLES["19_bundled_line.pdf"])
    assert failed(result) == {"line_match"}
    assert "itemised invoice" in result["message"]


def test_approval_explains_a_small_difference(tmp_path):
    message = run(tmp_path / "e.db", "18_within_tolerance.pdf", SAMPLES["18_within_tolerance.pdf"])["message"]
    assert "Exact PO reference PO-1004" in message
    assert message.count("+1.0%, within the 2% tolerance") == 2


@pytest.mark.parametrize("changes", [
    dict(po_number=None),  # matched by content, on prices that include tax
    dict(subtotal=ORDERS["PO-1013"]["subtotal"], tax_lines=[dict(
        name="GST", rate_percent=18, amount=round(ORDERS["PO-1013"]["subtotal"] * 0.18, 2))]),
])
def test_other_ways_of_showing_included_tax(tmp_path, changes):
    invoice = Invoice(**{**SAMPLES["20_tax_included.pdf"].model_dump(), **changes})
    assert run(tmp_path / "t.db", "20_tax_included.pdf", invoice)["status"] == "approved"


def test_included_tax_does_not_hide_an_overcharge(tmp_path):
    invoice = truth("INV-533", "PO-1013", unit_price=7316 * 1.1, subtotal=None, tax_lines=[], prices_include_tax=True,
                    total_amount=round(ORDERS["PO-1013"]["total"] * 1.1, 2))
    assert {"line_match", "amount"} <= failed(run(tmp_path / "o.db", "20_tax_included.pdf", invoice))
