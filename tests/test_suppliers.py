"""Supplier scorecards. Offline."""

import pytest

from apkit import refdata
from apkit.review import review
from interface import insight, scorecard, shell, supplier_register
from test_insight import history_of
from test_stage_4 import app, go, html, metrics, process  # noqa: F401


def found(history):
    return {c.name: c for c in scorecard.cards(*refdata.load(), history)}


def of(history, number):
    """The scorecard that holds one sample's run, and the run."""
    run = next(r for r in history if r["filename"].startswith(number))
    return next(c for c in found(history).values() if run in c.runs), run


def test_every_supplier_with_an_order_is_listed_before_any_invoice():
    cards = found([])
    assert {o.vendor_id for o in refdata.load()[1]} == {c.key for c in cards.values()}
    assert all(c.first_time is None and c.gap is None and not c.problems for c in cards.values())


def test_invoices_are_counted_once_and_other_documents_are_left_out(tmp_path):
    history = history_of(tmp_path / "r.db", "01", "04", "05", "12", "15")
    counted = [r["run_id"] for c in found(history).values() for r in c.runs]
    invoices = [r["run_id"] for r in history if insight.field(r, "document_type") == "invoice"]
    assert sorted(counted) == sorted(invoices) and len(counted) == len(history) - 1  # 15 is not an invoice


def test_prices_are_compared_with_the_order_and_a_duplicate_is_not_counted(tmp_path):
    history = history_of(tmp_path / "r.db", "01", "04", "05")
    clean, run = of(history, "01")
    assert clean.gap == pytest.approx(0) and {p.run["run_id"] for p in clean.prices if p.run["filename"][:2] in ("01", "04")} == {run["run_id"]}
    dear, run = of(history, "05")
    stated = next(c["detail"] for c in run["checks"] if c["name"] == "line_match")
    worst = scorecard.by_item(dear)[0]
    assert worst["gap"] > 0.02 and f"{worst['gap']:.1%} above the PO price" in stated  # the same figure as the decision


def test_first_time_means_without_a_person(tmp_path):
    db = tmp_path / "r.db"
    history = history_of(db, "05")
    before, run = of(history, "05")
    assert before.first_time == 0 and before.waiting == 1
    review(run["run_id"], "Asha", True, "Price rise agreed", {}, db)
    after, _ = of(history_of(db), "05")
    assert after.first_time == 0 and after.waiting == 0 and after.problems  # approved, but not first time
    assert sum(scorecard.approved_value(after).values()) == insight.amount(after.runs[0])


def test_the_page_lists_opens_and_leads_to_the_invoices(app):  # noqa: F811
    process(app, "05_over_tolerance.pdf")
    run = app.session_state["result"]
    go(app, shell.SUPPLIERS)
    assert app.title[0].value == "Suppliers" and "Approved first time" in html(app)
    app.button(key=f"sup_open_{run['vendor_key']}").click().run()
    assert not app.exception and metrics(app)["Approved first time"] == "0%" and metrics(app)["Price difference"].startswith("+")
    next(b for b in app.button if b.label == supplier_register.INVOICES).click().run()
    assert not app.exception and app.title[0].value == "Invoices"
    assert app.session_state["history_vendor"] == [run["invoice"]["vendor_name"]]


@pytest.mark.parametrize("category", list(supplier_register.CATEGORIES))
def test_every_category_opens(app, category):  # noqa: F811
    go(app, shell.SUPPLIERS)
    app.session_state["supplier_category"] = category
    app.run()
    assert not app.exception
