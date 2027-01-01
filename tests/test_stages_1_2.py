"""Offline tests: no API calls. Extraction is replaced with fixed data."""

import json
from datetime import date
from pathlib import Path

import pytest

from apkit import refdata
from apkit.extraction import ExtractionError
from apkit.intake import FileRejected, inspect_pdf
from apkit.models import Invoice
from apkit.pipeline import process
from apkit.validation import validate

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"
TODAY = date(2026, 12, 26)


def make_invoice(**changes) -> Invoice:
    data = dict(
        document_type="invoice", invoice_count=1, vendor_name="ABC Technologies Pvt Ltd", vendor_tax_id="27AAAAA0001A1Z5",
        invoice_number="INV-501", invoice_date="2026-12-10", due_date=None, currency="INR", po_number="PO-1001",
        line_items=[dict(description="Dell Latitude Laptop", product_code=None, quantity=100, unit="unit",
                         unit_price=50000, line_total=5000000)],
        subtotal=5000000, discount=None, freight=None, other_charges=None,
        tax_lines=[dict(name="GST", rate_percent=18, amount=900000)], prices_include_tax=False,
        total_amount=5900000, unreadable_fields=[], notes=[],
    )
    data.update(changes)
    return Invoice(**data)


def statuses(invoice):
    return {check.name: check.status for check in validate(invoice, today=TODAY)}


def test_reference_data_is_valid():
    vendors, pos = refdata.load_samples()
    assert 25 <= len(pos) <= 40
    assert len({p.po_number for p in pos}) == len(pos)
    assert {p.vendor_id for p in pos} <= {v.vendor_id for v in vendors}


def test_every_sample_has_an_expected_result():
    expected = json.loads((ROOT / "data/expected_results.json").read_text())
    assert set(expected) == {p.name for p in SAMPLES.glob("*.pdf")}


@pytest.mark.parametrize("name", ["16_corrupt.pdf", "17_password_protected.pdf"])
def test_unreadable_files_are_refused(name):
    with pytest.raises(FileRejected):
        inspect_pdf((SAMPLES / name).read_bytes())


def test_scans_are_detected():
    assert inspect_pdf((SAMPLES / "10_scanned_clean.pdf").read_bytes()).scanned
    assert not inspect_pdf((SAMPLES / "01_clean_laptops.pdf").read_bytes()).scanned


def test_clean_invoice_passes():
    assert set(statuses(make_invoice()).values()) == {"passed"}


def test_missing_and_unreadable_fields_fail():
    result = statuses(make_invoice(invoice_number=None, total_amount=None, unreadable_fields=["total_amount"]))
    assert result["mandatory_fields"] == "failed"
    assert result["legibility"] == "failed"
    assert result["total"] == "not_checked"


def test_wrong_total_fails():
    assert statuses(make_invoice(total_amount=5900500))["total"] == "failed"


def test_rounding_difference_is_allowed():
    assert statuses(make_invoice(total_amount=5900000.60))["total"] == "passed"


def test_future_date_fails():
    assert statuses(make_invoice(invoice_date="2027-01-05"))["invoice_date"] == "failed"


def run(tmp_path, extract, sample="01_clean_laptops.pdf"):
    return process(sample, (SAMPLES / sample).read_bytes(), extract=extract, db=tmp_path / "test.db")


def test_pipeline_outcomes(tmp_path):
    assert run(tmp_path, lambda _: make_invoice())["status"] == "approved"
    # A fresh history each time: the same file again would be a duplicate.
    (tmp_path / "b").mkdir()
    assert run(tmp_path / "b", lambda _: make_invoice(invoice_number=None))["status"] == "pending_review"
    assert run(tmp_path, lambda _: make_invoice(document_type="quotation"))["status"] == "rejected"


def test_api_failure_is_not_a_rejection(tmp_path):
    def broken(_):
        raise ExtractionError("Could not connect.")

    assert run(tmp_path, broken)["status"] == "processing_error"
