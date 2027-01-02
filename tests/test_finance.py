"""The daily email to finance: what it lists, once each, and what happens when sending fails. No email is ever sent here."""

import smtplib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from apkit import finance, storage
from apkit.review import review
from interface import components, finance_email, shell, watcher
from test_insight import history_of
from test_stage_3 import SAMPLES, run
from test_stage_4 import app, go, html, pick, process as process_on_screen  # noqa: F401

TO = ["finance@buyer.example"]


def write(runs, now):
    return finance_email.write(runs, 30, now)


@pytest.fixture
def day(tmp_path):
    """Two approved and one held."""
    db, now, sent = tmp_path / "f.db", datetime.now(timezone.utc), []
    history_of(db, "01", "02", "05")

    def waiting(at=now):
        return finance.pending(storage.list_results(db), finance.state(db), at)

    def send(using=lambda *m: sent.append(m), at=now, runs=None):
        runs = waiting(at) if runs is None else runs
        finance.send_reviewed(TO, [r["run_id"] for r in runs], "Asha", write(runs, at), using, at, db)

    return SimpleNamespace(db=db, now=now, sent=sent, waiting=waiting, send=send)


def test_each_approval_is_sent_once_with_who_sent_it(day):
    day.send()
    (to, subject, text, page), = day.sent
    assert to == TO and subject.startswith("2 invoices approved for payment")
    for name in ("01_clean_laptops.pdf", "02_vendor_name_variant.pdf"):
        assert SAMPLES[name].invoice_number in text and SAMPLES[name].invoice_number in page
    assert SAMPLES["05_over_tolerance.pdf"].invoice_number not in text and day.waiting() == []  # the other is still held
    assert "Asha sent the daily email to finance@buyer.example" in components.trail(storage.list_results(day.db)[-1])
    held = next(r["run_id"] for r in storage.list_results(day.db) if r["status"] == "pending_review")
    review(held, "Ravi", True, "Agreed", {}, day.db)
    assert [r["run_id"] for r in day.waiting()] == [held]  # approved later, so it is in the next one, alone
    day.send()
    assert "Ravi" in day.sent[1][2] and "Approved despite" in day.sent[1][2]


def test_an_outdated_draft_is_not_sent(day):
    old = day.waiting()
    day.send()
    with pytest.raises(finance.Changed):  # a second person had the same draft open
        day.send(runs=old)
    assert len(day.sent) == 1


def test_two_people_pressing_send_together_send_one_email(day):
    runs = day.waiting()

    def busy(*message):
        with pytest.raises(finance.Changed):
            day.send(runs=runs)
        day.sent.append(message)

    day.send(busy, runs=runs)
    assert len(day.sent) == 1


@pytest.mark.parametrize("to, by", [([], "Asha"), (TO, " ")])
def test_an_address_and_a_name_are_needed(day, to, by):
    with pytest.raises(ValueError):
        finance.send_reviewed(to, [r["run_id"] for r in day.waiting()], by, ("", "", ""), day.sent.append, day.now, day.db)
    assert not day.sent and len(day.waiting()) == 2


def test_the_reminder_comes_at_the_chosen_time_until_it_is_sent(day):
    def ready(at):
        return finance.ready(finance.load(day.db), finance.state(day.db), at)

    due = finance.last_slot(day.now, finance.Options()) + timedelta(days=1, minutes=1)
    assert not ready(due)  # off until it is switched on
    finance.save(finance.Options(on=True), day.now, day.db)
    assert not ready(day.now) and ready(due) and ready(due + timedelta(days=1)) and not day.sent
    day.send(at=due)
    assert not ready(due + timedelta(hours=1)) and ready(due + timedelta(days=1))


def test_older_approvals_are_left_out_at_first(tmp_path):
    db = tmp_path / "o.db"
    history_of(db, "01")
    later = datetime.now(timezone.utc) + timedelta(days=3)
    assert finance.pending(storage.list_results(db), {}, later) == []


def test_a_failed_email_leaves_the_draft_as_it_was(day):
    def refuse(*_):
        raise finance.NotSent("Could not connect.")

    with pytest.raises(finance.NotSent):
        day.send(refuse)
    assert len(day.waiting()) == 2
    day.send()
    assert len(day.sent) == 1


@pytest.mark.parametrize("arrived, left", [(True, 0), (False, 2)])
def test_an_email_that_may_have_gone_waits_for_an_answer(day, arrived, left):
    def drop(*_):
        raise finance.Unclear("lost")

    with pytest.raises(finance.Unclear):
        day.send(drop)
    assert day.waiting() == [] and len(finance.unclear(storage.list_results(day.db), day.now)) == 2
    finance.settle(arrived, day.now, day.db)
    assert len(day.waiting()) == left


def test_a_crash_while_sending_counts_as_unclear(day):
    class Killed(BaseException):
        pass

    def crash(*_):
        raise Killed

    with pytest.raises(Killed):
        day.send(crash)
    history = storage.list_results(day.db)
    assert finance.unclear(history, day.now) == [] and len(finance.unclear(history, day.now + timedelta(minutes=11))) == 2


def test_no_account_number_is_sent_and_a_changed_one_is_pointed_out(tmp_path):
    db, name = tmp_path / "b.db", "01_clean_laptops.pdf"
    held = run(db, name, SAMPLES[name].model_copy(update={"bank_accounts": ["99990000111122"], "vendor_name": SAMPLES[name].vendor_name}))
    assert held["status"] == "pending_review"
    done = review(held["run_id"], "Asha <b>", True, "Phoned", {}, db)
    _, text, page = finance_email.write([{**done, "uploaded_at": "2026-12-20T10:00:00+00:00"}], 30, datetime.now(timezone.utc))
    for body in (text, page):
        assert "99990000111122" not in body and "Phone the supplier before paying" in body and "never gives or changes bank details" in body
    assert "<b>" not in page.split("<tbody>")[1].split("</tbody>")[0]  # text from people and documents is not run as HTML


def test_credit_notes_are_deducted(tmp_path):
    db = tmp_path / "c.db"
    run(db, "01_clean_laptops.pdf", SAMPLES["01_clean_laptops.pdf"])
    first = storage.list_results(db)[0]
    credit = {**first, "invoice": {**first["invoice"], "document_type": "credit_note", "total_amount": 1000.0, "credited_invoice_numbers": ["INV-501"]}}
    _, text, _ = finance_email.write([credit, first], 30, datetime.now(timezone.utc))
    assert "Total after credit notes" in text and "deduct it (invoice INV-501)" in text and "-₹1,000.00" in text


def test_only_usable_addresses_are_accepted():
    assert finance.recipients(" A@b.example; c@d.example ") == ["a@b.example", "c@d.example"]
    assert finance.recipients(None) == finance.recipients("finance") == finance.recipients("a@b.example, oops") == []


@pytest.mark.parametrize("step, problem, expected", [
    ("connect", OSError(), finance.NotSent), ("login", smtplib.SMTPAuthenticationError(535, b"no"), finance.SignInError),
    ("send", smtplib.SMTPRecipientsRefused({}), finance.NotSent), ("send", smtplib.SMTPServerDisconnected(), finance.Unclear),
    ("send", TimeoutError(), finance.Unclear)])
def test_what_each_mail_server_problem_means(monkeypatch, step, problem, expected):
    def at(name):
        def act(*_, **__):
            if name == step:
                raise problem
        return act

    def connect(server, port, **_):
        assert (server, port) == ("smtp.gmail.com", 465)
        at("connect")()
        return SimpleNamespace(login=at("login"), send_message=at("send"), quit=at("quit"))

    monkeypatch.setattr(smtplib, "SMTP_SSL", connect)
    with pytest.raises(expected):
        finance.deliver("a@b.example", "abcd efgh", "imap.gmail.com", TO, "S", "T", "<p>T</p>")


def test_on_screen(app, monkeypatch):  # noqa: F811
    running, sent = watcher.Watcher("ap@buyer.example", "p", "imap.example"), []
    monkeypatch.setattr(watcher, "current", lambda: running)
    monkeypatch.setattr(finance, "deliver", lambda *m: sent.append(m))
    go(app, shell.SETTINGS)
    assert pick(app.button, "Review and send").disabled  # nothing approved yet
    process_on_screen(app, "01_clean_laptops.pdf")
    go(app, shell.DASHBOARD)
    assert "Review and send" not in [b.label for b in app.button]  # no reminder unless asked for
    go(app, shell.INVOICES)
    pick(app.button, "Email finance (1)").click().run()
    assert not app.exception and "Before you pay" in html(app) and pick(app.button, "Send to finance").disabled
    go(app, shell.DASHBOARD)
    now = datetime.now(timezone.utc)
    finance.save(finance.Options(on=True), now - timedelta(days=2), storage.DEFAULT_DB)
    app.run()
    assert not app.exception and "1 approved invoice ready to send" in html(app)
    pick(app.button, "Review and send").click().run()
    assert not app.exception and "Before you pay" in html(app) and pick(app.button, "Send to finance").disabled
    pick(app.checkbox, "I have checked the address and the list").check().run()
    pick(app.button, "Send to finance").click().run()
    assert "email address" in app.error[0].value and not sent
    pick(app.text_input, "To").input("Finance@buyer.example").run()
    pick(app.text_input, "Your name").input("Asha").run()
    assert not sent
    pick(app.button, "Send to finance").click().run()
    assert not app.exception and len(sent) == 1 and sent[0][3] == TO
    go(app, shell.INVOICES)
    assert pick(app.button, "Email finance").disabled  # all told
    go(app, shell.SETTINGS)
    assert pick(app.button, "Review and send").disabled and "1 listed" in html(app) and TO[0] in html(app)
