"""When waiting invoices must be paid. Offline."""

from datetime import date, timedelta

from apkit import settings, storage
from interface import insight, shell, tables
from interface.text import due_in
from test_stage_4 import app, go, html, pick, process  # noqa: F401

TODAY = date(2026, 12, 31)


def run(number, due=None, issued="2026-12-10", kind="invoice", status="pending_review", total=100):
    return {"run_id": number, "status": status, "uploaded_at": "2026-12-20", "invoice": {
        "invoice_number": number, "due_date": due, "invoice_date": issued, "document_type": kind, "total_amount": total, "currency": "INR"}}


def test_a_printed_date_wins_and_terms_fill_the_gap():
    assert insight.due(run("A", "2026-12-15"), 30) == (date(2026, 12, 15), True)
    assert insight.due(run("A"), 30) == (date(2027, 1, 9), False)
    assert insight.due(run("A", "end of month"), 30) == (date(2027, 1, 9), False)
    for nothing in (run("A", issued=None), run("A", issued="soon"), run("A", "2026-12-15", kind="credit_note"), {**run("A"), "invoice": None}):
        assert insight.due(nothing, 30) is None
    assert insight.due(run("A"), 0) is None


def test_groups_and_order():
    def group(day):
        return insight.due_group(insight.Due(day, True), TODAY)
    assert [group(TODAY + timedelta(days=n)) for n in (-1, 0, 7, 8)] == ["Overdue", "Due in 7 days", "Due in 7 days", "Due later"]
    history = [run("late", "2027-03-01"), run("none", issued=None), run("over", "2026-12-01"), run("soon", "2027-01-02"),
               run("paid?", "2026-01-01", status="approved")]
    assert [r["run_id"] for r in sorted(insight.waiting(history), key=lambda r: insight.due_order(r, 30))] == ["over", "soon", "late", "none"]
    assert [g["count"] for g in insight.waiting_by_due(history, 30, TODAY)] == [1, 1, 1, 1]  # the approved one is left out
    assert [due_in(TODAY + timedelta(days=n), TODAY) for n in (-2, -1, 0, 1, 8)] == ["2 days overdue", "1 day overdue", "Today", "In 1 day", "08 Jan 2027"]


def test_the_export_says_where_the_date_came_from():
    base = {"message": "", "checks": [], "matched_po": None}
    text = tables.export([{**run("A", "2026-12-15"), **base}, {**run("B"), **base}], 30).decode("utf-8-sig")
    assert "2026-12-15,Printed" in text and '2027-01-09,"Estimated, 30 days"' in text


def test_the_dashboard_leads_to_the_overdue_invoices(app):  # noqa: F811
    process(app, "05_over_tolerance.pdf")
    settings.save(settings.Rules(payment_days=1), storage.DEFAULT_DB)  # so the sample, dated 10 December 2026, is overdue
    go(app, shell.DASHBOARD)
    assert "Overdue" in html(app)
    pick(app.button, "Review overdue invoices").click().run()
    assert not app.exception and app.title[0].value == "Review Queue" and app.session_state["queue_due"] == "Overdue"
    assert "overdue*" in html(app) and any((b.key or "").startswith("q_open_") for b in app.button)
    pick(app.button, "Start reviewing").click().run()
    assert not app.exception and "Payment due (estimated)</small>" in html(app)
    settings.save(settings.Rules(payment_days=0), storage.DEFAULT_DB)
    app.run()
    assert not app.exception and "Payment due" not in html(app)
