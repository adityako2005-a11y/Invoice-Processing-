"""The 42-case test pack, run through the real matching and decisions. Offline: contents are supplied as if already read."""

import io
import sys
from pathlib import Path

import pytest
from pypdf import PdfReader

from apkit import posheet, refdata
from apkit.models import Invoice
from apkit.pipeline import process

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import generate_test_pack as pack  # noqa: E402

CASES = pack.build_cases()


def reading(bill, count=1):
    """What a correct reading of the document looks like."""
    included = bill.get("tax_included", False)
    return Invoice(
        document_type={"QUOTATION": "quotation", "CREDIT NOTE": "credit_note"}.get(bill["title"], "invoice"),
        invoice_count=count, invoice_start_pages=list(range(1, count + 1)) if count > 1 else [],
        vendor_name=bill["name"], vendor_tax_id=bill["tax_id"] or None, invoice_number=bill["number"], invoice_date=bill["day"], due_date=None,
        currency=bill["currency"], po_number=bill["po"], additional_po_numbers=bill["more_pos"],
        line_items=[dict(product_code=l["product_code"], description=l["description"], quantity=l["quantity"], unit=l["unit"],
                         unit_price=l["unit_price"], line_total=round(l["quantity"] * l["unit_price"], 2), po_number=l.get("po"))
                    for l in bill["lines"]],
        subtotal=None if included else bill["subtotal"], discount=bill["discount"] or None, freight=bill["freight"] or None,
        other_charges=bill["other"] or None,
        tax_lines=[] if bill.get("no_gst") else [dict(name="GST", rate_percent=18 if included else bill["rate"], amount=None if included else bill["tax"])],
        prices_include_tax=included, total_amount=None if bill.get("unreadable") else bill["total"],
        credited_invoice_numbers=[bill["credits"]] if bill.get("credits") else [], bank_accounts=[bill["bank"]] if bill.get("bank") else [],
        unreadable_fields=["total_amount"] if bill.get("unreadable") else [], notes=[])


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    """The whole pack in order, with the spreadsheet uploaded as the app does it."""
    folder = tmp_path_factory.mktemp("pack")
    patch = pytest.MonkeyPatch()
    patch.setattr(refdata, "UPLOADED", folder / "uploaded")
    refdata.use_file((pack.PACK / pack.SHEET).read_bytes())
    found = {}
    for case in CASES:
        content = (pack.PACK / "invoices" / case["file"]).read_bytes()
        bills = list(case["bills"])
        answers = [reading(bills[0], len(bills)), *map(reading, bills)] if len(bills) > 1 else [reading(bills[0])]
        by_page = {}
        if len(bills) > 1:  # each separated invoice is read again; find it by its number
            for b in bills:
                by_page[b["number"]] = reading(b)

        def read(pdf, answers=answers, by_page=by_page):
            text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)
            inside = [n for n in by_page if n in text]
            return by_page[inside[0]] if len(inside) == 1 else answers[0]

        found[case["number"]] = process(case["file"], content, extract=read, db=folder / "pack.db")
    patch.undo()
    return found


def test_the_pack_is_complete():
    assert len(CASES) == 42 == len(list((pack.PACK / "invoices").glob("*.pdf")))
    vendors, orders = posheet.parse((pack.PACK / pack.SHEET).read_bytes(), refdata.load_samples()[0])
    assert len(orders) == len(pack.ORDERS)
    assert not {o.po_number for o in orders} & {o.po_number for o in refdata.load_samples()[1]}


def test_the_unregistered_supplier_keeps_its_gst_status():
    vendors, _ = posheet.parse((pack.PACK / pack.SHEET).read_bytes(), refdata.load_samples()[0])
    assert next(v for v in vendors if v.name == "Sunrise Repair Collective").gst_status == "unregistered"


@pytest.mark.parametrize("case", CASES, ids=[c["file"][:-4] for c in CASES])
def test_each_case(results, case):
    result = results[case["number"]]
    assert result["status"] == case["status"], result["message"]
    assert {c["name"] for c in result["checks"] if c["status"] == "failed"} == case["fails"], result["message"]
    if len(case["bills"]) > 1:
        assert len(result["split_runs"]) == 2


@pytest.mark.parametrize("case", CASES, ids=[c["file"][:-4] for c in CASES])
def test_the_pdf_shows_what_the_case_says(case):
    """Scans have no text, and the locked file cannot be opened."""
    reader = PdfReader(io.BytesIO((pack.PACK / "invoices" / case["file"]).read_bytes()))
    if reader.is_encrypted:
        return
    text = " ".join("".join(p.extract_text() for p in reader.pages).split())
    if case["file"][3:] in ("scanned_two_pages.pdf", "smudged_total.pdf"):
        assert not text and len(reader.pages) == (2 if "two_pages" in case["file"] else 1)
        return
    for bill in case["bills"]:
        for shown in filter(None, (bill["name"], bill["number"], bill["po"], bill["tax_id"], pack.money(bill["total"]))):
            assert shown in text
