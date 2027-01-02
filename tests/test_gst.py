"""The supplier's GSTIN: judged by whether GST is charged and by the supplier's GST status on record. Offline."""

import pytest

from apkit import posheet, refdata, settings
from apkit.models import Vendor
from apkit.review import ReviewError, review
from apkit.rules import gst_charged, gst_status, tax_id_check
from interface import components, vendor_email
from test_stage_3 import SAMPLES, failed, run, truth

ANY = "01_clean_laptops.pdf"
GSTIN = "27AAAAA0001A1Z5"  # ABC Technologies, V001, on record
NO_GST = dict(tax_lines=[], subtotal=5900000, total_amount=5900000)  # what PO-1001 comes to without GST


def supplier(gst="", tax_id=""):
    return Vendor(vendor_id="S1", name="Sunrise Repairs", tax_id=tax_id, status="approved", gst_status=gst)


def invoice(tax_id=None, gst=True, **changes):
    return truth("INV-501", "PO-1001", vendor_tax_id=tax_id, **({} if gst else NO_GST), **changes)


def judged(vendor, **reading):
    return tax_id_check(invoice(**reading), vendor)


# --- What is on record, and what is charged ---


@pytest.mark.parametrize("vendor, status", [
    (None, ""), (supplier(), ""), (supplier(tax_id=GSTIN), "registered"),
    (supplier("unregistered"), "unregistered"), (supplier("composition", GSTIN), "composition")])
def test_gst_status_on_record(vendor, status):
    assert gst_status(vendor) == status


@pytest.mark.parametrize("lines, prices_include_tax, charged", [
    ([dict(name="GST", rate_percent=18, amount=1800)], False, True),
    ([dict(name="GST", rate_percent=18, amount=None)], True, True),  # prices include it, so no amount is shown
    ([dict(name="GST", rate_percent=0, amount=0)], False, False),
    ([dict(name="GST", rate_percent=None, amount=0.4)], False, False),  # rounding, not tax
    ([], False, False)])
def test_whether_gst_is_charged(lines, prices_include_tax, charged):
    assert gst_charged(invoice(tax_lines=lines, prices_include_tax=prices_include_tax))[0] is charged


# --- Every branch of the rule, in the order it asks ---


def test_an_unreadable_tax_id_needs_a_person_even_from_an_overseas_supplier():
    check = judged(supplier("overseas"), unreadable_fields=["vendor_tax_id"])
    assert check.status == "failed" and "could not be read" in check.detail


def test_gst_does_not_apply_to_an_overseas_supplier():
    check = judged(supplier("overseas"))
    assert check.status == "passed" and "overseas" in check.detail


@pytest.mark.parametrize("vendor", [supplier(tax_id=GSTIN), supplier(), None])
def test_a_printed_gstin_passes(vendor):
    check = judged(vendor, tax_id=GSTIN)
    assert check.status == "passed" and not check.rejects


@pytest.mark.parametrize("status", ["unregistered", "exempt"])
def test_a_gstin_from_a_supplier_recorded_as_unregistered_questions_the_record(status):
    check = judged(supplier(status), tax_id=GSTIN, gst=False)
    assert check.status == "failed" and f"recorded as {status}" in check.detail and "vendor record" in check.detail


def test_a_composition_supplier_may_not_charge_gst():
    check = judged(supplier("composition", GSTIN), tax_id=GSTIN)
    assert check.status == "failed" and "bill of supply" in check.detail
    assert judged(supplier("composition", GSTIN), tax_id=GSTIN, gst=False).status == "passed"


@pytest.mark.parametrize("vendor", [supplier(tax_id=GSTIN), supplier("unregistered"), supplier("exempt"), supplier(), None])
def test_gst_charged_without_a_gstin_fails_whoever_the_supplier(vendor):
    check = judged(vendor)
    assert check.status == "failed" and not check.rejects
    assert "GST of 900,000.00 is charged, but no supplier GSTIN is printed" in check.detail


@pytest.mark.parametrize("status", ["unregistered", "exempt"])
def test_no_gstin_and_no_gst_passes_for_a_supplier_recorded_as_unregistered(status):
    check = judged(supplier(status), gst=False)
    assert check.status == "passed" and status in check.detail


@pytest.mark.parametrize("vendor, words", [
    (supplier(tax_id=GSTIN), "recorded as registered"), (supplier("composition"), "recorded as composition"),
    (supplier(), "not on record"), (None, "not on record")])
def test_no_gstin_and_no_gst_needs_a_person_for_anyone_else(vendor, words):
    check = judged(vendor, gst=False)
    assert check.status == "failed" and words in check.detail


def test_whitespace_is_not_a_gstin():
    assert judged(supplier(tax_id=GSTIN), tax_id="  ").status == "failed"


# --- Through the whole process ---


def test_the_amount_no_longer_matters(tmp_path):
    small = run(tmp_path / "a.db", ANY, truth("BRL-1", "PO-1005", quantity=1, vendor_tax_id=None))
    assert small["status"] == "pending_review" and failed(small) == {"vendor_tax_id"}
    settings.write("rules", {"tax_id_from": 1e12}, tmp_path / "b.db")  # saved by an earlier version: ignored
    assert failed(run(tmp_path / "b.db", "27_no_tax_id.pdf", SAMPLES["27_no_tax_id.pdf"])) == {"vendor_tax_id"}


def test_a_printed_gstin_is_listed_as_a_passed_check(tmp_path):
    result = run(tmp_path / "a.db", ANY, SAMPLES[ANY])
    assert result["status"] == "approved"
    assert next(c for c in result["checks"] if c["name"] == "vendor_tax_id")["status"] == "passed"


def test_a_reviewer_may_approve_with_a_reason_and_it_is_recorded(tmp_path):
    db = tmp_path / "a.db"
    held = run(db, ANY, invoice())
    done = review(held["run_id"], "Asha", True, "Supplier confirmed its GSTIN by email", db=db)
    assert done["status"] == "approved" and done["review"]["overridden_checks"] == ["vendor_tax_id"]


def test_an_unreadable_tax_id_can_be_typed_in(tmp_path):
    db = tmp_path / "a.db"
    held = run(db, ANY, invoice(unreadable_fields=["vendor_tax_id"]))
    assert failed(held) == {"vendor_tax_id", "legibility"}
    done = review(held["run_id"], "Asha", True, "Read from the PDF", {"vendor_tax_id": GSTIN}, db=db)
    assert done["status"] == "approved" and done["review"]["overridden_checks"] == []
    assert done["review"]["changes"] == [{"field": "vendor_tax_id", "from": None, "to": GSTIN}]


def test_a_missing_tax_id_cannot_be_typed_in(tmp_path):
    db = tmp_path / "a.db"
    held = run(db, ANY, invoice())
    with pytest.raises(ReviewError, match="only when it is printed"):
        review(held["run_id"], "Asha", True, "Looked it up", {"vendor_tax_id": GSTIN}, db=db)


# --- The supplier's GST status in the spreadsheet ---

HEADING = "po_number,vendor_name,vendor_status,vendor_gst_status,po_date,valid_until,tax_percent,product_code,description,quantity,unit_price"


def sheet(*rows):
    return "\n".join([HEADING, *rows]).encode()


def test_an_unregistered_supplier_from_the_spreadsheet(tmp_path):
    refdata.use_file(sheet("S-1,Sunrise Repairs,approved,Unregistered,2026-10-05,2027-03-31,0,LAT-55,Dell Latitude Laptop,10,50000",
                           "S-2,Sunrise Repairs,approved,,2026-10-05,2027-03-31,0,LAT-55,Dell Latitude Laptop,10,50000"))
    vendors, orders = refdata.load()
    assert next(v for v in vendors if v.name == "Sunrise Repairs").gst_status == "unregistered"
    reading = truth("SR-1", "PO-1001", quantity=10, vendor_name="Sunrise Repairs", vendor_tax_id=None)
    reading = reading.model_copy(update={"po_number": "S-1", "tax_lines": [], "total_amount": reading.subtotal})
    assert reading.subtotal == 500000
    assert run(tmp_path / "a.db", ANY, reading)["status"] == "approved"
    # The same supplier charging GST: half the order, so only the GST itself is wrong
    charged = truth("SR-2", "PO-1001", quantity=5, vendor_name="Sunrise Repairs", vendor_tax_id=None).model_copy(update={"po_number": "S-2"})
    assert charged.total_amount == 295000
    assert failed(run(tmp_path / "b.db", ANY, charged)) == {"vendor_tax_id", "po_tax"}


def test_the_spreadsheet_fills_in_a_status_never_recorded_but_cannot_replace_one():
    vendors = posheet.parse(sheet("P-1,Quickfix Traders,,composition,2026-10-05,2027-03-31,18,A,Thing,1,10",
                                  "P-2,Quickfix Traders,,registered,2026-10-05,2027-03-31,18,A,Thing,1,10"), refdata.load_samples()[0])[0]
    assert next(v for v in vendors if v.name == "Quickfix Traders").gst_status == "composition"


def test_a_wrong_gst_status_is_refused():
    with pytest.raises(posheet.SheetError, match="vendor_gst_status 'pending' must be one of: registered, composition"):
        refdata.use_file(sheet("P-1,Quickfix Traders,,pending,2026-10-05,2027-03-31,18,A,Thing,1,10"))


def test_the_status_survives_export_and_upload():
    vendors, orders = refdata.load_samples()
    vendors[0] = vendors[0].model_copy(update={"gst_status": "composition"})
    exported = posheet.export(vendors, orders)
    assert posheet.parse(exported, [v.model_copy(update={"gst_status": ""}) for v in vendors])[0][0].gst_status == "composition"


# --- What the reviewer is told, and what the supplier is asked ---


def held(reading, checks=("vendor_tax_id",)):
    return {"run_id": "RUN-2026-0001", "status": "pending_review", "invoice": reading.model_dump(), "email": None,
            "checks": [{"name": name, "status": "failed", "detail": "Why."} for name in checks]}


@pytest.mark.parametrize("reading, asked", [
    (invoice(), "GST of ₹9,00,000.00 is charged, but your GSTIN is not printed on the invoice. Please send a corrected tax invoice"),
    (invoice(gst=False), "Please confirm whether you are registered for GST"),
    (invoice(tax_id=GSTIN), "registered under the composition scheme"),
])
def test_the_vendor_email_asks_for_what_is_missing(reading, asked):
    assert asked in vendor_email.draft(held(reading))[1]


def test_no_email_when_the_fault_is_in_our_own_record():
    assert vendor_email.draft(held(invoice(tax_id=GSTIN, gst=False))) is None


@pytest.mark.parametrize("reading, title", [
    (invoice(), "Ask the vendor for a corrected tax invoice"),
    (invoice(gst=False), "Confirm the supplier's GST registration"),
    (invoice(unreadable_fields=["vendor_tax_id"]), "Type in the supplier tax ID"),
])
def test_the_suggested_action_fits_the_case(tmp_path, reading, title):
    assert components.suggestion(run(tmp_path / "a.db", ANY, reading))[0] == title
