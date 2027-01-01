"""Under review by vendor, on the dashboard. Offline."""

from interface import components, insight, shell
from test_stage_4 import app, go, html, process  # noqa: F401  (app is a fixture)


def run(vendor, when, total, status="pending_review"):
    return {"status": status, "uploaded_at": when, "invoice": {"vendor_name": vendor, "total_amount": total, "currency": "INR", "document_type": "invoice"}}


def test_vendors_are_ranked_by_what_is_waiting():
    history = [run("B", "2026-12-20", 10), run("A", "2026-12-25", 5), run("A", "2026-12-26", 7), run("C", "2026-12-01", 3),
               run("B", "2026-12-01", 99, "approved")]
    rows = insight.waiting_by_vendor(history)
    assert [(r["vendor"], r["count"]) for r in rows] == [("A", 2), ("C", 1), ("B", 1)]
    assert rows[0]["values"] == {"INR": 12} and rows[0]["since"] == "2026-12-25"
    shown = components.ranking([{"vendor": "<b>x</b>", "count": 1, "value": "1", "waited": "Today"}])
    assert "<b>x" not in shown


def test_the_dashboard_shows_the_ranking(app):  # noqa: F811
    process(app, "05_over_tolerance.pdf")
    go(app, shell.DASHBOARD)
    page = html(app)
    assert 'class="ranking"' in page and "Sharda Industrial Components Ltd" in page and "Today" in page