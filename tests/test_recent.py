"""The pieces the invoice lists share, and Invoice Intake without a list of its own. Offline."""

from interface import recent
from test_stage_4 import app, html, process  # noqa: F401  (app is a fixture)


def test_invoice_intake_has_no_invoice_list(app):  # noqa: F811
    process(app, "01_clean_laptops.pdf")
    app.button(key="back").click().run()
    assert not app.exception
    assert "Recent invoices" not in html(app) and not [b for b in app.button if (b.key or "").startswith("open_")]


def test_invoice_text_is_escaped():
    run = {"run_id": "r", "filename": "f.pdf", "status": "approved", "uploaded_at": "2026-12-30T19:22:00+00:00", "checks": [], "purchase_order": None,
           "invoice": {"vendor_name": "x", "invoice_number": "1", "currency": "<i>", "total_amount": 5, "document_type": "invoice"}}
    assert "<i>" not in recent._amount(run, False)
    assert "<b>" not in recent._tag("<b>x</b>", "gray") and recent._received(run) == "30 Dec, 19:22"
