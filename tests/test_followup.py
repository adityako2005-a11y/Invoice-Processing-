"""A corrected invoice takes the place of the one that was held, but only when nothing else has changed. Offline."""

import pytest

from apkit import followup, refdata, storage
from apkit.pipeline import process
from apkit.review import ReviewError, review
from apkit.rules import billed_amounts
from interface import components, insight, shell, vendor_email
from test_stage_3 import ROOT, SAMPLES, failed, run, truth
from test_stage_4 import app, go, html, pick, process as process_on_screen  # noqa: F401

HELD, VENDOR = "05_over_tolerance.pdf", "billing@sharda.example"
FIXED = "01_clean_laptops.pdf"  # only its bytes are used, as a file that differs from the first one


def good(**changes):
    return truth("SIC-7781", "PO-1004", **changes)


def reply(db, invoice, sender=VENDOR, subject="Re: Query", name=FIXED):
    source = {"sender": sender, "subject": subject, "received_at": "2026-12-20T10:00:00+00:00"} if sender else None
    return process(name, (ROOT / "samples" / name).read_bytes(), extract=lambda _: invoice, db=db, source=source)


def saved(db, run_id):
    return next(r for r in storage.list_results(db) if r["run_id"] == run_id)


@pytest.fixture
def asked(tmp_path):
    """(database, run ID) of an invoice with too high a price, whose supplier has been emailed."""
    db = tmp_path / "f.db"
    held = run(db, HELD, SAMPLES[HELD])["run_id"]
    followup.ask(held, VENDOR, db)
    return db, held


def test_a_proper_correction_is_approved_and_replaces_the_original(asked):
    db, held = asked
    done = reply(db, good(invoice_date="2026-12-15"))
    assert done["status"] == "approved" and done["correction"]["of"] == held
    changes = {c["field"]: c["asked"] for c in done["correction"]["changes"]}
    assert changes == {"Invoice date": None, "Unit price, line 1": True, "Subtotal": None, "Tax": None, "Invoice total": None}
    old = saved(db, held)
    assert (old["status"], old["replaced_by"]) == ("replaced", done["run_id"]) and old["before"]["status"] == "pending_review"
    with pytest.raises(ReviewError, match="no longer"):
        review(held, "Asha", True, "x", {}, db)
    # Only the new version uses up the purchase order.
    assert float(billed_amounts(refdata.load()[1], storage.list_results(db))["PO-1004"]) == good().total_amount
    page = components.correction(done)
    assert "₹13,750.00" in page and "₹12,500.00" in page and "Not asked for" not in page
    assert "Vendor asked" in components.trail(old) and "Replaced" in components.trail(old) and "10.0%" in components.trail(old)


@pytest.mark.parametrize("changes, named", [
    (dict(bank_accounts=["99990000111122"]), "bank account"),
    (dict(quantity=40), "quantity, line 1"),
    (dict(vendor_tax_id=None), "supplier tax ID"),
    (dict(discount=100.0), "discount"),
])
def test_any_other_change_goes_to_a_person_and_replaces_nothing(asked, changes, named):
    db, held = asked
    result = reply(db, good(**changes))
    assert result["status"] == "pending_review" and "correction" in failed(result)
    assert named in result["message"] and saved(db, held)["status"] == "pending_review"
    assert vendor_email.draft(result) is None and "Unexpected change" in insight.exceptions(result)
    assert "Not asked for" in components.correction(result)


def test_a_reply_from_another_address_goes_to_a_person(asked):
    db, held = asked
    result = reply(db, good(), sender="billing@sharda-pay.example")
    assert result["status"] == "pending_review" and failed(result) == {"correction"}
    assert saved(db, held)["status"] == "pending_review"
    done = review(result["run_id"], "Asha", True, "Confirmed by phone", {}, db)
    assert done["status"] == "approved" and done["review"]["overridden_checks"] == ["correction"]
    assert saved(db, held)["status"] == "replaced"


def test_rejecting_the_reply_leaves_the_original_waiting(asked):
    db, held = asked
    review(reply(db, good(), sender="x@y.example")["run_id"], "Asha", False, "Not genuine", {}, db)
    assert followup.waiting(saved(db, held))
    assert reply(db, good(), name="03_different_layout.pdf")["status"] == "pending_review"  # a rejected twin is still looked at


def test_an_upload_by_hand_is_recognised_too(asked):
    db, held = asked
    assert reply(db, good(), sender=None)["status"] == "approved" and saved(db, held)["status"] == "replaced"


def test_a_correction_that_is_still_wrong_takes_over_and_can_be_corrected_again(asked):
    db, held = asked
    second = reply(db, good(unit_price=13000))
    assert second["status"] == "pending_review" and "correction" not in failed(second) and "duplicate" not in failed(second)
    assert saved(db, held)["status"] == "replaced"
    followup.ask(second["run_id"], VENDOR, db)
    third = reply(db, good(), name="03_different_layout.pdf")
    assert third["status"] == "approved" and saved(db, second["run_id"])["status"] == "replaced"


def test_a_still_wrong_correction_can_be_reviewed(asked):
    db, _ = asked
    second = reply(db, good(unit_price=13000))
    done = review(second["run_id"], "Asha", True, "Agreed", {}, db)
    assert done["status"] == "approved" and "duplicate" not in done["review"]["overridden_checks"]


def test_a_new_invoice_number_is_linked_by_the_subject_but_not_trusted(asked):
    db, held = asked
    renumbered = truth("SIC-7999", "PO-1004")
    subject = "Re: " + vendor_email.draft(saved(db, held))[0]
    result = reply(db, renumbered, subject=subject)
    assert result["correction"]["of"] == held and failed(result) == {"correction"} and "invoice number" in result["message"]


def test_without_a_change_it_is_an_ordinary_duplicate(asked):
    db, _ = asked
    same = reply(db, SAMPLES[HELD])
    assert same["correction"] is None and "duplicate" in failed(same)


# --- Nobody pressed "Mark as sent" ---


@pytest.fixture
def held(tmp_path):
    db = tmp_path / "h.db"
    return db, run(db, HELD, SAMPLES[HELD])["run_id"]


def duplicate(result):
    return next(c for c in result["checks"] if c["name"] == "duplicate")


@pytest.mark.parametrize("sender", [None, VENDOR])
def test_a_correction_nobody_recorded_asking_for_is_noted_not_flagged(held, sender):
    db, first = held
    done = reply(db, good(), sender=sender)
    assert done["status"] == "approved" and done["correction"]["of"] == first and insight.corrects(done)
    assert duplicate(done)["status"] == "passed" and "corrected version of invoice SIC-7781" in duplicate(done)["detail"]
    assert saved(db, first)["status"] == "replaced"
    page = components.correction(done)
    assert "Corrected version of invoice SIC-7781" in page and "Not a duplicate." in page and "sked for" not in page


def test_a_copy_that_puts_nothing_right_is_a_duplicate(held):
    db, _ = held
    for copy in (SAMPLES[HELD], SAMPLES[HELD].model_copy(update={"bank_accounts": ["99990000111122"]})):
        result = reply(db, copy)
        assert result["correction"] is None and duplicate(result)["status"] == "failed" and not insight.corrects(result)


def test_an_unexpected_change_is_held_but_not_as_a_duplicate(held):
    db, first = held
    result = reply(db, good(bank_accounts=["99990000111122"]), sender=None)
    assert result["status"] == "pending_review" and "correction" in failed(result) and "duplicate" not in failed(result)
    assert "not among the problems found: bank account" in result["message"] and saved(db, first)["status"] == "pending_review"


def test_a_correction_emailed_by_someone_else_is_held(tmp_path):
    db, name = tmp_path / "s.db", "03_different_layout.pdf"
    first = reply(db, SAMPLES[HELD], name=name)
    result = reply(db, good(), sender="x@y.example")
    assert failed(result) == {"correction"} and "earlier version came from" in result["message"]
    assert saved(db, first["run_id"])["status"] == "pending_review"


def test_a_correction_of_a_rejected_invoice_is_noted_and_the_rejection_stands(held):
    db, first = held
    review(first, "Asha", False, "Price above PO", {}, db)
    done = reply(db, good())
    assert done["status"] == "approved" and insight.corrects(done) and saved(db, first)["status"] == "rejected"
    assert reply(db, good(), name="03_different_layout.pdf")["status"] == "rejected"  # the correction itself, sent twice


def test_an_approved_invoice_is_never_replaced(asked):
    db, held = asked
    review(held, "Asha", True, "Agreed", {}, db)
    result = reply(db, good())
    assert result["status"] == "pending_review" and result["correction"] is None and saved(db, held)["status"] == "approved"


def test_a_correction_counts_as_a_repeat_once_the_original_is_approved(asked):
    db, held = asked
    late = reply(db, good(), sender="x@y.example")
    review(held, "Asha", True, "Agreed", {}, db)
    done = review(late["run_id"], "Asha", True, "Agreed", {}, db)
    assert "duplicate" in done["review"]["overridden_checks"]  # accepted by a person, and on the record
    assert saved(db, held)["status"] == "approved"


def test_the_same_correction_sent_twice_is_rejected(asked):
    db, _ = asked
    assert reply(db, good())["status"] == "approved"
    assert reply(db, good(), name="03_different_layout.pdf")["status"] == "rejected"


def test_a_missing_tax_id_can_be_supplied(tmp_path):
    db, name = tmp_path / "t.db", "27_no_tax_id.pdf"
    held = run(db, name, SAMPLES[name])
    followup.ask(held["run_id"], VENDOR, db)
    done = reply(db, truth("NW/26-27/0533", "PO-1032"))
    assert done["status"] == "approved", done["message"]
    assert [c["field"] for c in done["correction"]["changes"]] == ["Supplier tax ID"]


@pytest.mark.parametrize("address", ["", "someone", "a@b", "a@b.example, c"])
def test_an_address_is_needed(tmp_path, address):
    db = tmp_path / "f.db"
    held = run(db, HELD, SAMPLES[HELD])["run_id"]
    with pytest.raises(followup.RequestError):
        followup.ask(held, address, db)
    assert not followup.waiting(saved(db, held))


def test_records_saved_before_this_existed_still_open(tmp_path):
    old = run(tmp_path / "f.db", HELD, SAMPLES[HELD])
    del old["correction"]
    assert components.correction(old) == "" and components.trail(old) and not followup.waiting(old)


def test_on_screen(app):  # noqa: F811
    process_on_screen(app, HELD)
    db, held = storage.DEFAULT_DB, app.session_state["result"]["run_id"]
    pick(app.button, "Draft vendor email").click().run()
    pick(app.text_input, "To").input(VENDOR).run()
    pick(app.button, "Mark as sent").click().run()
    assert not app.exception and followup.waiting(saved(db, held))
    assert "Waiting for the vendor" in html(app) and VENDOR in html(app)
    done = reply(db, good())
    go(app, shell.DASHBOARD)
    assert "<span>Replaced</span><b>1</b>" in html(app)
    app.session_state["history_run"] = held
    go(app, shell.INVOICES)
    pick(app.button, "Open the corrected invoice").click().run()
    assert not app.exception and app.session_state["history_run"] == done["run_id"] and "what changed" in html(app)
    pick(app.button, "Open the earlier version").click().run()
    assert not app.exception and "Replaced by a corrected invoice" in html(app) and "Why it was held" in html(app)
    go(app, shell.SUPPLIERS)
