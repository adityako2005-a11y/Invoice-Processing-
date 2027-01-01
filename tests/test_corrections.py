"""Correcting any value that was read."""

import pytest

from apkit import storage
from apkit.review import ReviewError, review
from interface import corrections
from test_edge_cases import process_on_screen, run
from test_stage_3 import SAMPLES
from test_stage_4 import app, html, pick  # noqa: F401

NAME = "01_clean_laptops.pdf"
GOOD = SAMPLES[NAME]


def misread(**changes):
    return GOOD.model_copy(update=changes)


def line(**changes):
    return [GOOD.line_items[0].model_copy(update=changes), *GOOD.line_items[1:]]


@pytest.mark.parametrize("wrong, fix", [
    (dict(line_items=line(quantity=99.0)), {"line_1_quantity": GOOD.line_items[0].quantity}),
    (dict(line_items=line(unit_price=1.0)), {"line_1_unit_price": GOOD.line_items[0].unit_price}),
    (dict(subtotal=1.0), {"subtotal": GOOD.subtotal}),
    (dict(tax_lines=[GOOD.tax_lines[0].model_copy(update={"amount": 1.0}), *GOOD.tax_lines[1:]]), {"tax_1_amount": GOOD.tax_lines[0].amount}),
    (dict(freight=700.0), {"freight": 0.0}),
    (dict(vendor_name="Smudge Ltd"), {"vendor_name": GOOD.vendor_name}),
    (dict(currency="USD"), {"currency": GOOD.currency}),
    (dict(bank_accounts=["999999"]), {"bank_account_1": "50200012345678"}),
])
def test_a_misread_value_is_corrected_and_recorded(tmp_path, wrong, fix):
    db = tmp_path / "c.db"
    held = run(db, NAME, misread(**wrong))
    assert held["status"] == "pending_review"
    if "bank_account_1" in fix:  # whatever the vendor record holds
        from apkit import refdata
        vendor = next(v for v in refdata.load()[0] if v.vendor_id == held["vendor_key"])
        fix = {"bank_account_1": vendor.bank_account}
    done = review(held["run_id"], "Asha", True, "Read from the PDF", fix, db)
    assert done["status"] == "approved" and done["review"]["overridden_checks"] == []
    (field, value), = fix.items()
    change, = done["review"]["changes"]
    assert (change["field"], change["to"]) == (field, value) and change["from"] != value
    assert done["review"]["system_decision"]["invoice"] == held["invoice"]  # what was read is kept


def test_a_line_is_corrected_while_it_moves_to_another_po(tmp_path):
    db = tmp_path / "c.db"
    held = run(db, NAME, misread(po_number="PO-9999", line_items=line(quantity=99.0)))
    done = review(held["run_id"], "Asha", True, "Read from the PDF",
                  {"po_number": "PO-1001", "line_1_quantity": GOOD.line_items[0].quantity}, db)
    assert done["status"] == "approved" and done["matched_po"] == "PO-1001"
    assert done["invoice"]["line_items"][0]["quantity"] == GOOD.line_items[0].quantity


@pytest.mark.parametrize("fix, why", [
    ({"line_9_quantity": 1.0}, "no line 9"), ({"line_0_quantity": 1.0}, "no line 0"), ({"line_1_colour": "red"}, "cannot be corrected"),
    ({"run_id": "x"}, "cannot be corrected"), ({"subtotal": float("nan")}, "number"), ({"line_1_quantity": "ten"}, "number"),
    ({"due_date": "soon"}, "due date as"), ({"currency": "Rupees"}, "three-letter")])
def test_a_value_that_makes_no_sense_is_refused(tmp_path, fix, why):
    db = tmp_path / "c.db"
    held = run(db, NAME, misread(subtotal=1.0))
    with pytest.raises(ReviewError, match=why):
        review(held["run_id"], "Asha", True, "x", fix, db)
    assert storage.list_results(db)[0]["status"] == "pending_review"


def test_the_list_offers_everything_that_was_read():
    listed = corrections.options(GOOD.model_dump())
    assert {"vendor_name", "vendor_tax_id", "invoice_number", "invoice_date", "due_date", "currency", "po_number", "subtotal", "discount",
            "freight", "other_charges", "total_amount", "line_1", "tax_1"} <= set(listed)
    assert "vendor_tax_id" not in corrections.options(misread(vendor_tax_id=None).model_dump())  # not printed
    note = corrections.options(SAMPLES["33_credit_note.pdf"].model_dump())
    assert "credited_invoice_number" in note and "po_number" not in note


def test_on_screen(app):  # noqa: F811
    process_on_screen(app, "05_over_tolerance.pdf")
    run_id = app.session_state["result"]["run_id"]
    key = f"latest_{run_id}"
    app.radio(key=f"choice_{key}").set_value("Correct a value").run()
    chosen = app.multiselect(key=f"fix_{key}")
    assert chosen.value == []  # nothing looks misread, so nothing is suggested
    chosen.set_value(["line_1", "due_date", "invoice_number"]).run()
    assert not app.exception
    price = app.number_input(key=f"line_1_unit_price_{key}")
    was = price.value
    price.set_value(was - 1)
    app.text_input(key=f"invoice_number_{key}").input("")
    pick(app.text_input, "Your name").input("Asha")
    pick(app.text_input, "Reason (required)").input("Read from the PDF")
    app.button(key=f"approve_{key}").click().run()
    assert "Enter a value for: Invoice number" in app.error[0].value
    app.text_input(key=f"invoice_number_{key}").input("SIC-7781")
    app.button(key=f"approve_{key}").click().run()
    assert not app.exception and not app.error
    done = app.session_state["result"]
    assert done["status"] == "approved" and [c["field"] for c in done["review"]["changes"]] == ["line_1_unit_price"]
    assert any("Line 1 unit price changed from" in m.value for m in app.markdown)
