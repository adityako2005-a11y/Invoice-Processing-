"""The 50 edge cases, run through the real matching and decisions. Offline: contents are supplied as if already read."""

import io
import sys
from pathlib import Path

import pytest
from pypdf import PdfReader

from apkit import posheet, refdata, storage
from apkit.models import Invoice
from apkit.pipeline import process

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import generate_edge_pack as pack  # noqa: E402

CASES = pack.build_cases()
KINDS = {"PROFORMA INVOICE": "proforma_invoice", "CREDIT NOTE": "credit_note"}


def reading(bill, count=1):
    """What a correct reading of the document looks like."""
    missing = bill.get("unreadable")
    halves = [("CGST", 9, bill["tax"] / 2), ("SGST", 9, bill["tax"] / 2)] if bill.get("split_tax") else [("GST", bill["rate"], bill["tax"])]
    return Invoice(
        document_type=KINDS.get(bill["title"], "invoice"), invoice_count=count, invoice_start_pages=list(range(1, count + 1)) if count > 1 else [],
        vendor_name=bill["name"], vendor_tax_id=bill["tax_id"] or None, invoice_number=None if missing == "invoice_number" else bill["number"],
        invoice_date=bill["day"], due_date=bill.get("due"), currency=bill["currency"], po_number=bill["po"], additional_po_numbers=bill["more_pos"],
        line_items=[dict(product_code=l["product_code"] or None, description=l["description"], quantity=l["quantity"], unit=l["unit"], unit_price=l["unit_price"],
                         line_total=l.get("line_total", round(l["quantity"] * l["unit_price"], 2)), po_number=l.get("po")) for l in bill["lines"]],
        subtotal=bill["subtotal"], discount=bill["discount"] or None, freight=bill["freight"] or None, other_charges=None,
        tax_lines=[] if bill.get("no_gst") else [dict(name=n, rate_percent=r, amount=a) for n, r, a in halves],
        prices_include_tax=False, total_amount=bill["total"], credited_invoice_numbers=[bill["credits"]] if bill.get("credits") else [],
        bank_accounts=[bill[k] for k in ("bank", "bank2") if bill.get(k)], unreadable_fields=[missing] if missing else [], notes=[])


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    """The whole pack in order, with nothing uploaded: the app starts with these purchase orders."""
    folder = tmp_path_factory.mktemp("edge")
    patch = pytest.MonkeyPatch()
    patch.setattr(refdata, "UPLOADED", folder / "uploaded")
    patch.setattr(refdata, "STARTER", pack.PACK / pack.SHEET)
    found = {}
    for case in CASES:
        bills = case["bills"]

        def read(pdf, bills=bills):
            if len(bills) == 1:
                return reading(bills[0])
            text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)
            inside = [b for b in bills if b["number"] in text]
            return reading(inside[0], len(inside))

        content = (pack.PACK / "invoices" / case["file"]).read_bytes()
        found[case["number"]] = process(case["file"], content, extract=read, db=folder / "edge.db")
    found["all"] = {r["run_id"]: r for r in storage.list_results(folder / "edge.db")}
    patch.undo()
    return found


def test_the_pack_is_complete():
    assert len(CASES) == 50 == len(list((pack.PACK / "invoices").glob("*.pdf")))
    assert len({c["what"] for c in CASES}) == len({c["file"][3:] for c in CASES}) == 50
    vendors, orders = posheet.parse((pack.PACK / pack.SHEET).read_bytes(), refdata.load_samples()[0])
    assert len(orders) == len(pack.ORDERS) == 50
    assert {v.name: v.gst_status for v in vendors if v.gst_status} == {s[0]: s[6] for s in pack.SUPPLIERS.values()}


@pytest.mark.parametrize("case", CASES, ids=[c["file"][:-4] for c in CASES])
def test_each_case(results, case):
    result = results[case["number"]]
    assert result["status"] == case["status"], result["message"]
    assert {c["name"] for c in result["checks"] if c["status"] == "failed"} == case["fails"], result["message"]
    if case["parts"]:
        assert [results["all"][run]["status"] for run in result["split_runs"]] == case["parts"]


@pytest.mark.parametrize("case", CASES, ids=[c["file"][:-4] for c in CASES])
def test_the_pdf_shows_what_the_case_says(case):
    """A scan has no text, and the damaged file cannot be opened."""
    if case["status"] == pack.ERROR:
        return
    content = (pack.PACK / "invoices" / case["file"]).read_bytes()
    text = " ".join("".join(p.extract_text() for p in PdfReader(io.BytesIO(content)).pages).split())
    if "smudged" in case["file"]:
        assert not text
        return
    for bill in case["bills"]:
        for shown in filter(None, (bill["name"], bill["number"], bill["po"], bill["tax_id"], bill.get("note"), bill.get("bank2"), pack.money(bill["total"]))):
            assert shown in text
        assert ("Payment due" in text) == bool(bill.get("due")) and ("CGST" in text) == bool(bill.get("split_tax"))


def test_the_app_starts_with_these_orders_until_others_are_uploaded(monkeypatch):
    monkeypatch.setattr(refdata, "STARTER", pack.PACK / pack.SHEET)
    assert refdata.load()[1][0].po_number == "PO-3001" and refdata.upload_stamp() is None
    refdata.use_file((ROOT / "data" / "purchase_orders.xlsx").read_bytes())
    assert refdata.load()[1][0].po_number == "PO-1001"
    refdata.use_samples()
    assert refdata.load()[1][0].po_number == "PO-3001"
