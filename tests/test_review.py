"""Reviewer decisions and simultaneous uploads. Offline."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from apkit import storage
from apkit.pipeline import process
from apkit.review import ReviewError, review
from test_stage_3 import ROOT, SAMPLES, run, truth
from test_stage_4 import app, html, pick, process as process_on_screen  # noqa: F401


def pending(db, name):
    result = run(db, name, SAMPLES[name])
    assert result["status"] == "pending_review"
    return result["run_id"]


def test_choosing_a_po_clears_an_ambiguous_match(tmp_path):
    db = tmp_path / "r.db"
    run_id = pending(db, "06_no_po_two_candidates.pdf")
    done = review(run_id, "Asha", True, "Confirmed with buyer", {"po_number": "PO-1006"}, db)
    assert (done["status"], done["matched_po"]) == ("approved", "PO-1006")
    assert done["review"]["changes"] == [{"field": "po_number", "from": None, "to": "PO-1006"}]
    assert done["review"]["overridden_checks"] == []
    assert done["review"]["system_decision"]["status"] == "pending_review"
    assert done["review"]["system_decision"]["invoice"]["po_number"] is None
    # The cleared invoice now uses up PO-1006, so only PO-1007 fits the next one.
    following = run(db, "07_no_po_one_candidate.pdf",
                    truth("KFS-1300", None, lines_from="PO-1006", invoice_date="2026-12-12"))
    assert following["matched_po"] == "PO-1007"


def test_supplying_an_unreadable_total_clears_it(tmp_path):
    db = tmp_path / "r.db"
    run_id = pending(db, "11_scanned_unreadable_total.pdf")
    with pytest.raises(ReviewError, match="total amount"):
        review(run_id, "Asha", True, "Looks fine", {}, db)
    with pytest.raises(ReviewError, match="name and a reason"):
        review(run_id, "Asha", True, " ", {"total_amount": 92040.0}, db)
    assert storage.list_results(db)[0]["status"] == "pending_review"  # failed attempts change nothing
    done = review(run_id, "Asha", True, "Read from the paper copy", {"total_amount": 92040.0}, db)
    assert done["status"] == "approved"
    assert done["review"]["overridden_checks"] == []


def test_accepted_exceptions_are_recorded(tmp_path):
    db = tmp_path / "r.db"
    done = review(pending(db, "05_over_tolerance.pdf"), "Asha", True, "Price rise agreed", {}, db)
    assert done["review"]["overridden_checks"] == ["line_match", "amount"]
    assert "Accepted despite" in done["message"]


def test_unapproved_vendor_cannot_be_cleared(tmp_path):
    db = tmp_path / "r.db"
    with pytest.raises(ReviewError, match="unapproved"):
        review(pending(db, "12_unapproved_vendor.pdf"), "Asha", True, "Trust me", {}, db)


def test_only_one_of_two_pending_copies_can_be_cleared(tmp_path):
    db = tmp_path / "r.db"
    first, second = (pending(db, "05_over_tolerance.pdf") for _ in range(2))
    review(first, "Asha", True, "Price rise agreed", {}, db)
    with pytest.raises(ReviewError, match="Duplicate"):
        review(second, "Asha", True, "Price rise agreed", {}, db)


def test_a_decision_is_final(tmp_path):
    db = tmp_path / "r.db"
    run_id = pending(db, "05_over_tolerance.pdf")
    assert review(run_id, "Asha", False, "Not agreed", {}, db)["status"] == "rejected"
    with pytest.raises(ReviewError, match="no longer pending"):
        review(run_id, "Ben", True, "Agreed", {}, db)


def test_simultaneous_copies_are_approved_once(tmp_path):
    db, copies = tmp_path / "r.db", 6
    ready = Barrier(copies)
    name = "01_clean_laptops.pdf"

    def extract(_):
        ready.wait()  # every copy finishes extraction at the same moment
        return SAMPLES[name]

    content = (ROOT / "samples" / name).read_bytes()
    with ThreadPoolExecutor(copies) as pool:
        results = list(pool.map(lambda _: process(name, content, extract=extract, db=db), range(copies)))
    assert sorted(r["status"] for r in results) == ["approved"] + ["rejected"] * (copies - 1)


def test_review_on_screen(app):  # noqa: F811
    process_on_screen(app, "06_no_po_two_candidates.pdf")
    approve = f"approve_latest_{app.session_state['result']['run_id']}"  # the number starts with the current year
    app.button(key=approve).click().run()
    assert "name and a reason" in app.error[0].value
    pick(app.selectbox, "Purchase order").select("PO-1006")
    pick(app.text_input, "Your name").input("Asha")
    pick(app.text_input, "Reason (required)").input("Confirmed with buyer")
    app.button(key=approve).click().run()
    assert not app.exception
    assert "Cleared by Asha" in html(app)
    assert app.session_state["result"]["status"] == "approved"
