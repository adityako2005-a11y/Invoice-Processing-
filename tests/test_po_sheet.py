"""Purchase orders from an uploaded spreadsheet. Offline."""

import io

import pytest
from openpyxl import Workbook, load_workbook
from streamlit.testing.v1 import AppTest

from apkit import posheet, refdata, settings, storage
from test_stage_3 import ROOT, SAMPLES, run, truth

HEADING = "po_number,vendor_name,vendor_status,po_date,valid_until,product_code,description,quantity,unit_price"


def csv_file(*rows, heading=HEADING):
    return "\n".join([heading, *rows]).encode()


def test_export_then_parse_gives_the_same_data():
    vendors, orders = refdata.load_samples()
    again = posheet.parse(posheet.export(vendors, orders), vendors)
    assert again == (vendors, orders)


def test_uploaded_file_replaces_the_purchase_orders(tmp_path):
    refdata.use_file(csv_file("PO-9001,ABC Technologies Pvt Ltd,,2026-10-05,2027-03-31,LAT-55,Dell Latitude Laptop,"
                             "100,50000"))
    assert [o.po_number for o in refdata.load()[1]] == ["PO-9001"]
    result = run(tmp_path / "a.db", "01_clean_laptops.pdf", SAMPLES["01_clean_laptops.pdf"])
    assert result["status"] == "pending_review"  # PO-1001 no longer exists
    assert result["candidates"] == ["PO-9001"]
    refdata.use_samples()
    assert len(refdata.load()[1]) == 36


def test_new_supplier_from_the_file_can_be_approved(tmp_path):
    refdata.use_file(csv_file('NEW-1,"Zenith Tools, Pune",approved,05/10/2026,31-03-2027,DR-1,Drill,10,"1,500"'))
    order = refdata.load()[1][0]
    assert (order.po_date, order.total, order.currency) == ("2026-10-05", 17700.0, "INR")
    invoice = truth("Z-1", "PO-1001").model_copy(update={"vendor_name": "Zenith Tools, Pune", "po_number": "NEW-1",
                                                         "vendor_tax_id": "29ZZZZZ0000Z1Z0"})
    invoice.line_items[0].product_code, invoice.line_items[0].description = "DR-1", "Drill"
    invoice.line_items[0].quantity, invoice.line_items[0].unit_price = 10, 1500
    invoice.line_items[0].line_total = invoice.subtotal = 15000
    invoice.tax_lines[0].amount, invoice.total_amount = 2700, 17700
    assert run(tmp_path / "n.db", "01_clean_laptops.pdf", invoice)["status"] == "approved"


def test_the_file_cannot_unblock_a_supplier():
    refdata.use_file(csv_file("P-1,Meridian Metals Pvt Ltd,approved,2026-10-05,2027-03-31,S,Steel,1,10"))
    vendors, orders = refdata.load()
    assert next(v for v in vendors if v.vendor_id == orders[0].vendor_id).status == "blocked"


def test_tolerance_comes_from_settings(tmp_path):
    name, db = "05_over_tolerance.pdf", tmp_path / "t.db"
    assert settings.load(db).tolerance_percent == 2
    settings.save(settings.Rules(tolerance_percent=15), db)
    result = run(db, name, SAMPLES[name])
    assert result["status"] == "approved" and result["purchase_order"]["tolerance_percent"] == 15


@pytest.mark.parametrize("content, message", [
    (b"a,b\n1,2", "Missing column"),
    (csv_file(), "no purchase orders"),
    (csv_file("P-1,Nobody Ltd,,2026-10-05,2027-03-31,A,Thing,1,10"), "new supplier"),
    (csv_file("P-1,Quickfix Traders,,2026-13-05,2027-03-31,A,Thing,1,10"), "not a date"),
    (csv_file("P-1,Quickfix Traders,,2026-10-05,2027-03-31,A,Thing,-1,10"), "quantity"),
    (csv_file("P-1,Quickfix Traders,,2026-10-05,2027-03-31,A,Thing,1,nan"), "unit_price"),
    (csv_file("P-1,Quickfix Traders,,2026-10-05,2027-03-31,A,Thing,1,10",
              "P-1,Quickfix Traders,,2026-10-06,2027-03-31,B,Other,1,10"), "disagrees"),
    (csv_file("P-1,Quickfix Traders,,2026-10-05,2027-03-31,A,Thing,1,10",
              "P-1,Quickfix Traders,,2026-10-05,2027-03-31,A,Thing,1,10"), "twice"),
    ("po_number,Müller".encode("cp1252"), "CSV UTF-8"),
])
def test_bad_files_are_refused_and_change_nothing(content, message):
    with pytest.raises(posheet.SheetError, match=message):
        refdata.use_file(content)
    assert not refdata.UPLOADED.exists()


def test_purchase_order_tab(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_DB", tmp_path / "app.db")
    monkeypatch.delenv("APP_PASSCODE", raising=False)
    refdata.use_file(csv_file("P-1,Quickfix Traders,,2026-10-05,2027-03-31,A,Thing,1,10"))
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    app.switch_page("app_pages/orders.py").run()
    assert not app.exception
    next(b for b in app.button if b.label == "Go back to the sample purchase orders").click().run()
    assert not app.exception and not refdata.UPLOADED.exists()


def test_excel_file_as_a_person_would_type_it():
    """Friendly headings, real numbers, a numeric PO number, blank rows and day-first text dates."""
    book = Workbook()
    book.active.append([h.replace("_", " ").title() for h in HEADING.split(",")])
    book.active.append([4501, "Quickfix Traders", None, "05-10-2026", "31/03/2027", "A", "Thing", 2, 10.5])
    book.active.append([])
    out = io.BytesIO()
    book.save(out)
    refdata.use_file(out.getvalue())
    order = refdata.load()[1][0]
    assert (order.po_number, order.po_date, order.subtotal) == ("4501", "2026-10-05", 21.0)


def test_exported_text_is_never_a_formula():
    vendors, orders = refdata.load_samples()
    orders[0].lines[0].description = "=1+1"
    sheet = load_workbook(io.BytesIO(posheet.export(vendors, orders))).active
    assert sheet.cell(2, posheet.COLUMNS.index("description") + 1).data_type == "s"


def test_damaged_excel_file_is_refused():
    with pytest.raises(posheet.SheetError, match="cannot be read"):
        refdata.use_file(b"PK not really a workbook")
