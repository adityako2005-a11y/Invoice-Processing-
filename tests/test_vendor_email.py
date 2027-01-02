"""The draft to a supplier: right figures, nothing internal, and none where writing back would be unsafe."""

from urllib.parse import parse_qs, urlsplit

import pytest

from apkit import settings, storage
from interface import shell, vendor_email
from test_insight import history_of
from test_stage_4 import app, go, pick, process as process_on_screen  # noqa: F401


def runs(tmp_path, *numbers):
    return {r["filename"][:2]: r for r in history_of(tmp_path / "v.db", *numbers)}


def test_an_overcharge_is_set_out_in_figures(tmp_path):
    subject, body = vendor_email.draft(runs(tmp_path, "05")["05"])
    assert subject.startswith("Query on invoice SIC-7781 [Ref 20") and subject.endswith("-0001]")
    assert "Dear Sharda Industrial Components" in body and "₹12,98,000.00" in body
    assert "₹13,750.00" in body and "₹12,500.00" in body and "(+10.0%)" in body
    assert "RUN-" not in body and "tolerance" not in body


def test_a_duplicate_is_only_asked_about(tmp_path):
    result = runs(tmp_path, "01", "04")["04"]
    _, body = vendor_email.draft(result)
    assert "already received this invoice" in body and "1. " in body and "2. " not in body and "RUN-" not in body


def test_nothing_is_drafted_when_all_is_well_or_writing_back_is_unsafe(tmp_path):
    found = runs(tmp_path, "01", "12")
    assert vendor_email.draft(found["01"]) is None and vendor_email.withheld(found["01"]) is None
    assert vendor_email.draft(found["12"]) is None and "supplier" in vendor_email.withheld(found["12"])


def test_our_own_approval_limit_is_not_the_suppliers_business(tmp_path):
    result = dict(runs(tmp_path, "01")["01"], status="pending_review")
    result["checks"] = [{"name": "approval_limit", "status": "failed", "detail": "x", "rejects": False}]
    assert vendor_email.draft(result) is None


def test_gmail_opens_in_the_chosen_account(tmp_path):
    db = tmp_path / "s.db"
    assert settings.send_from(db) == "" and "authuser" not in vendor_email.gmail_link("a@c.example", "Q", "B")
    settings.set_send_from(" Accounts@Buyer.example ", db)
    link = vendor_email.gmail_link("a@c.example", "Q", "B", settings.send_from(db))
    assert parse_qs(urlsplit(link).query)["authuser"] == ["accounts@buyer.example"]
    with pytest.raises(ValueError):
        settings.set_send_from("not an address", db)


def test_the_account_is_set_on_screen_and_shown_in_the_draft(app):  # noqa: F811
    go(app, shell.SETTINGS)
    pick(app.text_input, "Send vendor emails from").input("accounts@buyer.example")
    pick(app.button, "Save email settings").click().run()
    assert not app.exception and settings.send_from(storage.DEFAULT_DB) == "accounts@buyer.example"
    process_on_screen(app, "05_over_tolerance.pdf")
    pick(app.button, "Draft vendor email").click().run()
    assert not app.exception and pick(app.text_input, "From").value == "accounts@buyer.example"


def test_the_links_carry_the_text_unchanged():
    body = "Line 1: 2% & more?\nKind regards"
    sent = parse_qs(urlsplit(vendor_email.gmail_link("a+b@c.example", "Q & A", body)).query)
    assert (sent["to"], sent["su"], sent["body"]) == (["a+b@c.example"], ["Q & A"], [body])
    assert parse_qs(urlsplit(vendor_email.mail_link("a@c.example", "Q & A", body)).query)["body"] == [body]
