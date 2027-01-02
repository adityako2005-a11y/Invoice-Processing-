"""One invoice that covers several purchase orders. Offline."""

import pytest

from apkit import refdata, storage
from apkit.matching import po_references
from apkit.models import Invoice
from apkit.review import ReviewError, review
from apkit.rules import billed_amounts
from interface import components, insight
from test_stage_3 import ORDERS, SAMPLES, failed, run, truth, two_pos
from test_stage_4 import app, html, pick, process as process_on_screen  # noqa: F401

TWO, OVER = "21_two_pos.pdf", "22_two_pos_one_overcharged.pdf"


def shares(result):
    return {a["po_number"]: a["amount"] for a in result["allocations"]}


def billed(db):
    return billed_amounts(refdata.load()[1], storage.list_results(db))


def test_each_po_is_charged_only_its_own_lines(tmp_path):
    db = tmp_path / "m.db"
    result = run(db, TWO, SAMPLES[TWO])
    assert (result["status"], result["matched_po"]) == ("approved", None)
    assert shares(result) == {n: ORDERS[n]["total"] for n in ("PO-1015", "PO-1016")}
    assert [float(billed(db)[n]) for n in ("PO-1015", "PO-1016")] == [ORDERS["PO-1015"]["total"], ORDERS["PO-1016"]["total"]]
    # Both are used up now, in money and in quantity, for later invoices on either one.
    later = run(db, "01_clean_laptops.pdf", truth("NW-9", "PO-1016", quantity=5))
    assert {"amount", "line_match"} <= failed(later)


def test_an_overcharge_is_blamed_on_the_right_po(tmp_path):
    result = run(tmp_path / "m.db", OVER, SAMPLES[OVER])
    problems = [c["detail"] for c in result["checks"] if c["status"] == "failed"]
    assert result["status"] == "pending_review" and len(problems) == 2
    assert all(p.startswith("PO-1018: ") for p in problems)
    assert "Line 2 unit price 300.00 is 25.0% above" in problems[0]


def test_an_overcharge_cannot_hide_behind_room_on_the_other_po(tmp_path):
    """PO-1016 is over by less than PO-1015 has left, so the combined total is within both POs together."""
    lines = SAMPLES[TWO].model_dump()["line_items"]
    lines[0].update(quantity=50, line_total=50 * 420)
    lines[1].update(quantity=30, line_total=30 * 3800)
    subtotal = 50 * 420 + 30 * 3800
    invoice = SAMPLES[TWO].model_dump() | dict(line_items=lines, subtotal=subtotal, total_amount=round(subtotal * 1.18, 2),
                                             tax_lines=[dict(name="GST", rate_percent=18, amount=round(subtotal * .18, 2))])
    assert invoice["total_amount"] < ORDERS["PO-1015"]["total"] + ORDERS["PO-1016"]["total"]
    result = run(tmp_path / "m.db", TWO, Invoice(**invoice))
    assert {c["detail"][:7] for c in result["checks"] if c["status"] == "failed"} == {"PO-1016"}


@pytest.mark.parametrize("invoice, words", [
    (two_pos("X-1", "PO-1015", "PO-1016", additional_po_numbers=["PO-9999"]), "PO-9999 does not exist"),
    (two_pos("X-2", "PO-1015", "PO-1016", additional_po_numbers=["PO-1001"]), "PO-1001 was not issued to this supplier"),
    (two_pos("X-3", "PO-1006", "PO-1007"), "could belong to PO-1006 or PO-1007"),
    (two_pos("X-4", "PO-1015", "PO-1016", additional_po_numbers=["PO-1016", "PO-1010"]), "no billed line belongs to PO-1010"),
    (two_pos("X-5", "PO-1015", "PO-1016", line_items=[dict(
        description="Mystery box", product_code="??-1", quantity=1, unit=None, unit_price=10, line_total=10)]), "is not on any of"),
])
def test_doubt_about_a_line_or_po_goes_to_a_person(tmp_path, invoice, words):
    result = run(tmp_path / "m.db", TWO, invoice)
    assert result["status"] == "pending_review" and result["allocations"] == []
    assert words in result["message"]


def test_a_cancelled_po_rejects_the_whole_invoice(tmp_path):
    assert run(tmp_path / "m.db", TWO, two_pos("X-6", "PO-1008", "PO-1011"))["status"] == "rejected"


def test_freight_and_excess_tax_are_checked_once(tmp_path):
    invoice = SAMPLES[TWO].model_copy(update={"freight": 500.0, "total_amount": SAMPLES[TWO].total_amount + 500})
    result = run(tmp_path / "m.db", TWO, invoice)
    assert [c["name"] for c in result["checks"]].count("extra_charges") == 1
    assert "extra_charges" in failed(result)
    assert sum(shares(result).values()) == pytest.approx(invoice.total_amount)


def test_a_repeated_reference_is_still_one_po(tmp_path):
    invoice = truth("INV-501", "PO-1001", additional_po_numbers=["po 1001"])
    assert po_references(invoice) == ["PO-1001"]
    result = run(tmp_path / "m.db", "01_clean_laptops.pdf", invoice)
    assert (result["status"], result["matched_po"]) == ("approved", "PO-1001")


def test_a_resent_invoice_is_still_a_duplicate(tmp_path):
    db = tmp_path / "m.db"
    run(db, TWO, SAMPLES[TWO])
    assert run(db, "01_clean_laptops.pdf", SAMPLES[TWO])["status"] == "rejected"


def test_reviewer_says_which_po_each_line_is_for(tmp_path):
    db = tmp_path / "m.db"
    held = run(db, TWO, two_pos("X-3", "PO-1006", "PO-1007"))["run_id"]
    with pytest.raises(ReviewError, match="every line"):
        review(held, "Asha", True, "Asked the buyer", {"line_pos": ["PO-1006", None]}, db)
    with pytest.raises(ReviewError, match="could belong"):
        review(held, "Asha", True, "Asked the buyer", {}, db)
    done = review(held, "Asha", True, "Asked the buyer", {"line_pos": ["PO-1006", "PO-1007"]}, db)
    assert done["status"] == "approved" and done["review"]["overridden_checks"] == []
    assert shares(done) == {"PO-1006": 100300, "PO-1007": 100300}
    assert [c["to"] for c in done["review"]["changes"]] == ["PO-1006", "PO-1007"]


def test_reviewer_can_split_an_invoice_that_names_no_po(tmp_path):
    db = tmp_path / "m.db"
    unnamed = SAMPLES[TWO].model_copy(update={"po_number": None, "additional_po_numbers": []})
    held = run(db, TWO, unnamed)
    assert held["status"] == "pending_review"
    done = review(held["run_id"], "Asha", True, "Two orders", {"line_pos": ["PO-1015", "PO-1016"]}, db)
    assert done["status"] == "approved" and set(shares(done)) == {"PO-1015", "PO-1016"}


def test_reviewer_can_put_every_line_on_one_po(tmp_path):
    db = tmp_path / "m.db"
    held = run(db, TWO, truth("X-7", "PO-1001", additional_po_numbers=["PO-9999"]))
    done = review(held["run_id"], "Asha", True, "Typing mistake", {"line_pos": ["PO-1001"]}, db)
    assert (done["status"], done["matched_po"], done["allocations"]) == ("approved", "PO-1001", [])
    assert done["review"]["changes"] == [
        {"field": "line_1_po_number", "from": None, "to": "PO-1001"},  # nothing was decided before
        {"field": "po_references", "from": "PO-1001, PO-9999", "to": "PO-1001"}]


def test_accepted_exceptions_are_listed_once(tmp_path):
    db = tmp_path / "m.db"
    held = run(db, OVER, SAMPLES[OVER])
    done = review(held["run_id"], "Asha", True, "Agreed", {"line_pos": ["PO-1017", "PO-1018"]}, db)
    assert done["review"]["overridden_checks"] == ["line_match", "amount"] and done["review"]["changes"] == []


def test_records_saved_before_this_existed_still_count(tmp_path):
    old = run(tmp_path / "m.db", "01_clean_laptops.pdf", SAMPLES["01_clean_laptops.pdf"])
    del old["allocations"], old["invoice"]["additional_po_numbers"], old["invoice"]["line_items"][0]["po_number"]
    order = next(o for o in refdata.load()[1] if o.po_number == "PO-1001")
    assert insight.usage(order, [old])["approved"] == 5900000
    assert insight.matched(old) == "PO-1001"
    assert "PO-1001" in components.invoice_facts(old)


def test_each_po_shows_its_own_result(tmp_path):
    db = tmp_path / "m.db"
    held = run(db, OVER, SAMPLES[OVER])
    shown = components.order_split(held)
    assert "2 purchase orders on this invoice" in shown and "until PO-1018 is resolved" in shown
    good, bad = shown.split("<section")[1:]
    assert "PO-1017" in good and "Passed" in good and "PO-1018" in bad and "Failed" in bad and "+25.0%" in bad
    assert components.headline(held) == "PO-1017 passed, but PO-1018 did not."
    done = review(held["run_id"], "Asha", True, "Agreed", {}, db)
    assert "A reviewer accepted PO-1018." in components.order_split(done)


def test_only_an_invoice_with_several_pos_is_split_on_screen(tmp_path):
    both = components.order_split(run(tmp_path / "a.db", TWO, SAMPLES[TWO]))
    assert both.count("Passed") == 2 and "Failed" not in both
    assert components.order_split(run(tmp_path / "b.db", "01_clean_laptops.pdf", SAMPLES["01_clean_laptops.pdf"])) == ""


def test_on_screen(app):  # noqa: F811
    process_on_screen(app, OVER)
    page = html(app)
    assert "PO-1017, PO-1018" in page and "+25.0%" in page
    run_id = app.session_state["result"]["run_id"]
    app.radio(key=f"choice_latest_{run_id}").set_value("Correct a value").run()
    assert [app.selectbox(key=f"line_po_{i}_latest_{run_id}").value for i in (0, 1)] == ["PO-1017", "PO-1018"]
    pick(app.text_input, "Your name").input("Asha")
    pick(app.text_input, "Reason (required)").input("Price agreed")
    app.button(key=f"approve_latest_{run_id}").click().run()
    assert not app.exception and app.session_state["result"]["status"] == "approved"
    used = {o.po_number: insight.usage(o, storage.list_results(storage.DEFAULT_DB)) for o in refdata.load()[1]}
    assert (used["PO-1017"]["approved"], used["PO-1018"]["approved"]) == (13806.0, 63720.0)
