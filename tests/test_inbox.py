"""Invoices by email. Offline: a small IMAP server runs inside the test, and Claude is replaced."""

import json
import re
import socketserver
import threading
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import anthropic
import imaplib
import pytest

from apkit import inbox, mailbox, storage
from apkit.extraction import ExtractionError, Sorting, classify_document
from apkit.mailbox import Mailbox, MailError, SignInError, parse
from apkit.pipeline import process
from interface import documents, shell, watcher
from test_stage_3 import ROOT, SAMPLES, reader
from test_stage_4 import app, html, pick  # noqa: F401

SUPPLIER, STRANGER = "billing@abctech.example", "someone@nowhere.example"


def figures(app):
    return dict(re.findall(r"<dt>([^<]+)</dt><dd>(\d+)</dd>", html(app)))


def pdf(name):
    return (ROOT / "samples" / name).read_bytes()


def message(*files, sender=SUPPLIER, subject="Invoice", extra=()):
    mail = EmailMessage()
    for header, value in extra:
        mail[header] = value
    mail["From"], mail["To"], mail["Subject"] = f"Accounts <{sender}>", "ap@example.com", subject
    mail.set_content("Please find attached.")
    for name, content in files:
        kind = ("application", "pdf") if name.endswith(".pdf") else ("image", "png")
        mail.add_attachment(content, maintype=kind[0], subtype=kind[1], filename=name)
    return mail.as_bytes()


@pytest.fixture
def server(monkeypatch):
    """Speaks just enough IMAP over a real socket. `mails` maps a UID to a raw email."""
    state = SimpleNamespace(mails={}, commands=[])

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            send = lambda data: self.wfile.write(data + b"\r\n")  # noqa: E731
            send(b"* OK ready")
            while line := self.rfile.readline().strip():
                tag, _, command = line.partition(b" ")
                state.commands.append(command.decode())
                word = command.upper()
                if word.startswith(b"CAPABILITY"):
                    send(b"* CAPABILITY IMAP4rev1")
                elif word.startswith(b"LOGIN") and b"abcdefgh" not in command:
                    send(tag + b" NO [AUTHENTICATIONFAILED] Invalid credentials")
                    continue
                elif word.startswith(b"EXAMINE"):
                    send(b"* %d EXISTS" % len(state.mails))
                    send(b"* OK [UIDVALIDITY 7] ok")
                elif word.startswith(b"UID SEARCH"):
                    send(b"* SEARCH " + b" ".join(str(u).encode() for u in state.mails))
                elif word.startswith(b"UID FETCH"):
                    raw = state.mails[int(word.split()[2])]
                    if b"BODY.PEEK" in word:
                        send(b"* 1 FETCH (UID 1 BODY[] {%d}" % len(raw))
                        self.wfile.write(raw)
                        send(b")")
                    else:
                        send(b'* 1 FETCH (UID 1 RFC822.SIZE %d INTERNALDATE "10-Dec-2026 10:30:00 +0530")' % len(raw))
                elif word.startswith(b"LOGOUT"):
                    send(b"* BYE")
                send(tag + b" OK done")

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler) as listener:
        listener.daemon_threads, listener.handle_error = True, lambda *_: None  # clients may just hang up
        threading.Thread(target=listener.serve_forever, daemon=True).start()
        port = listener.server_address[1]
        monkeypatch.setattr(mailbox.imaplib, "IMAP4_SSL", lambda host, ssl_context, timeout: imaplib.IMAP4("127.0.0.1", port, timeout))
        yield state
        listener.shutdown()


@pytest.fixture
def desk(server, tmp_path):
    """One round of checking, with counted stand-ins for both Claude calls."""
    db, sorted_, read = tmp_path / "mail.db", [], []
    by_content = {pdf(n): i for n, i in SAMPLES.items()}
    invoice_for = lambda content: reader(by_content.get(content) or SAMPLES["32_two_invoices_one_file.pdf"])(content)  # noqa: E731

    def classify(content):
        sorted_.append(content)
        found = by_content.get(content)
        return "quotation" if found and found.document_type == "quotation" else None

    def run(name, content, **options):
        read.append(name)
        return process(name, content, extract=invoice_for, **options)

    def check(**changes):
        with Mailbox("AP@example.com", "abcd efgh") as box:
            inbox.collect(box, documents.save, db)
        inbox.work(documents.find, documents.save, db, **{"classify": classify, "run": run, **changes})
        return {f["name"]: f["state"] for e in inbox.emails(db) for f in e["files"]}

    inbox.set_anyone_may_send(False, db)
    inbox.set_approved_senders([SUPPLIER], db)
    return SimpleNamespace(db=db, check=check, sorted=sorted_, read=read, mails=server.mails, commands=server.commands)


# --- Reading mail ---


def test_only_invoice_pdfs_are_processed_and_only_once(desk):
    desk.mails[1] = message(("a.pdf", pdf("01_clean_laptops.pdf")), ("quote.pdf", pdf("15_not_an_invoice.pdf")), ("logo.png", b"x"))
    assert desk.check() == {"a.pdf": "processed", "quote.pdf": "skipped"}
    result, = storage.list_results(desk.db)
    assert result["status"] == "approved"
    assert result["email"] == {"sender": SUPPLIER, "subject": "Invoice", "received_at": "2026-12-10T05:00:00+00:00"}
    email, = inbox.emails(desk.db)
    assert email["others"] == ["logo.png"] and email["files"][1]["reason"] == "Not an invoice: quotation"
    desk.check()
    assert len(desk.sorted) == 2 and len(desk.read) == 1  # nothing is paid for twice


def test_the_inbox_is_never_changed(desk):
    desk.mails[1] = message(("a.pdf", pdf("01_clean_laptops.pdf")))
    desk.check()
    assert any(c.startswith("EXAMINE") for c in desk.commands)
    assert not [c for c in desk.commands if re.search(r"SELECT|STORE|COPY|MOVE|EXPUNGE|BODY\[", c)]


def test_a_refused_sign_in_and_a_lost_connection(server, monkeypatch):
    with pytest.raises(SignInError, match="app password") as refused, Mailbox("a@b.example", "wrong"):
        pass
    assert "wrong" not in str(refused.value)

    def unreachable(*_, **__):
        raise OSError("down")
    monkeypatch.setattr(mailbox.imaplib, "IMAP4_SSL", unreachable)
    with pytest.raises(MailError, match="Could not connect"), Mailbox("a@b.example", "x"):
        pass


def test_unusual_emails():
    inner = EmailMessage()
    inner["From"], inner["Subject"] = SUPPLIER, "Original"
    inner.set_content("x")
    inner.add_attachment(b"%PDF-1", maintype="application", subtype="octet-stream", filename="..\\scan")
    outer = EmailMessage()
    outer["From"], outer["Subject"] = STRANGER, "Fwd"
    outer.set_content("see attached email")
    outer.add_attachment(inner)
    assert parse(outer.as_bytes(), "t").pdfs == [("scan", b"%PDF-1")]
    assert parse(b"garbage", "t").sender == ""
    assert parse(b"From: a@b.example, c@d.example\n\nhi", "t").sender == ""


def test_an_unreadable_email_does_not_stop_the_others(desk, monkeypatch):
    desk.mails.update({1: b"From: x\n\nbad", 2: message(("a.pdf", pdf("01_clean_laptops.pdf")))})
    real = mailbox.parse
    monkeypatch.setattr(mailbox, "parse", lambda raw, when: 1 / 0 if b"bad" in raw else real(raw, when))
    assert desk.check() == {"a.pdf": "processed"} and len(inbox.emails(desk.db)) == 2


# --- Who may send ---


def test_a_stranger_costs_nothing_until_allowed(desk):
    desk.mails[1] = message(("a.pdf", pdf("01_clean_laptops.pdf")), sender=STRANGER)
    assert desk.check() == {"a.pdf": "new"} and not desk.sorted
    assert len(inbox.held(inbox.emails(desk.db))) == 1
    inbox.allow_sender(STRANGER, desk.db)
    assert desk.check() == {"a.pdf": "processed"} and inbox.approved_senders(desk.db) == [SUPPLIER, STRANGER]


def test_anyone_may_send_unless_the_address_is_forged(desk):
    assert inbox.anyone_may_send(desk.db.with_name("new.db"))  # the default
    desk.mails.update({1: message(("a.pdf", pdf("01_clean_laptops.pdf")), sender=STRANGER), 2: message(
        ("b.pdf", pdf("03_different_layout.pdf")), sender=STRANGER, extra=[("Authentication-Results", "mx; dmarc=fail")])})
    assert desk.check() == {"a.pdf": "new", "b.pdf": "new"}
    inbox.set_anyone_may_send(True, desk.db)  # lets the waiting one through as well
    assert desk.check() == {"a.pdf": "processed", "b.pdf": "new"}
    desk.mails[3] = message(("c.pdf", pdf("08_split_first_instalment.pdf")), sender="new@other.example")
    assert desk.check()["c.pdf"] == "processed"


def test_a_forged_approved_address_is_held(desk):
    verdict = [("Authentication-Results", "mx.google.com; spf=fail; dmarc=fail (p=NONE) header.from=abctech.example"),
               ("Authentication-Results", "mx.google.com; dmarc=pass")]
    desk.mails[1] = message(("a.pdf", pdf("01_clean_laptops.pdf")), extra=verdict)
    assert desk.check() == {"a.pdf": "new"} and inbox.emails(desk.db)[0]["held"] == "forged"
    inbox.set_approved_senders([SUPPLIER, "@abctech.example"], desk.db)
    assert desk.check() == {"a.pdf": "new"}  # approving the address does not clear a forgery
    inbox.accept_email(inbox.emails(desk.db)[0]["id"], desk.db)
    assert desk.check() == {"a.pdf": "processed"}


def test_approved_sender_entries(tmp_path):
    db = tmp_path / "s.db"
    for bad in ("abctech", "@gmail.com", "a b@c.example", "@"):
        with pytest.raises(ValueError):
            inbox.set_approved_senders([SUPPLIER, bad], db)
    assert inbox.approved_senders(db) == []
    assert inbox.is_approved("x@abc.example", ["@abc.example"])
    assert not inbox.is_approved("x@evil-abc.example", ["@abc.example"]) and not inbox.is_approved("", ["@"])


def test_a_dismissed_email_stays_dismissed(desk):
    desk.mails[1] = message(("a.pdf", pdf("01_clean_laptops.pdf")), sender=STRANGER)
    desk.check()
    inbox.dismiss_email(inbox.emails(desk.db)[0]["id"], desk.db)
    inbox.allow_sender(STRANGER, desk.db)
    assert desk.check() == {"a.pdf": "dismissed"}


# --- What gets read ---


def test_a_persons_request_reads_a_file_that_was_skipped(desk):
    desk.mails.update({1: message(("a.pdf", pdf("15_not_an_invoice.pdf"))), 2: message(("b.pdf", pdf("01_clean_laptops.pdf")))})
    assert desk.check() == {"a.pdf": "skipped", "b.pdf": "processed"}
    (_, skipped), = inbox.with_state(inbox.emails(desk.db), "skipped")
    inbox.process_anyway(skipped["id"], desk.db)
    assert desk.check() == {"a.pdf": "processed", "b.pdf": "processed"}

def test_the_same_file_again_and_files_that_do_not_open(desk):
    same = ("a.pdf", pdf("01_clean_laptops.pdf"))
    desk.mails.update({1: message(same), 2: message(("again.pdf", same[1]), ("locked.pdf", pdf("17_password_protected.pdf")))})
    assert desk.check() == {"a.pdf": "processed", "again.pdf": "skipped", "locked.pdf": "unopened"}
    assert len(desk.sorted) == 1


def test_waiting_invoices_survive_an_outage(desk):
    desk.mails[1] = message(("a.pdf", pdf("01_clean_laptops.pdf")))

    def down(_):
        raise ExtractionError("Could not connect to the Claude API.")
    for _ in range(inbox.MAX_ATTEMPTS + 2):
        assert desk.check(classify=down) == {"a.pdf": "new"}
    assert desk.check() == {"a.pdf": "processed"}  # outages do not count against the file


def test_a_file_that_always_fails_is_given_to_a_person(desk):
    desk.mails.update({1: message(("bad.pdf", pdf("01_clean_laptops.pdf"))), 2: message(("b.pdf", pdf("03_different_layout.pdf")))})

    def picky(content):
        if content == pdf("01_clean_laptops.pdf"):
            raise ExtractionError("Claude API error 400", about_file=True)
    for _ in range(inbox.MAX_ATTEMPTS + 1):
        states = desk.check(classify=picky)
    assert states == {"bad.pdf": "failed", "b.pdf": "processed"}


def test_every_invoice_in_one_email_is_processed(desk):
    names = ["01_clean_laptops.pdf", "03_different_layout.pdf", "08_split_first_instalment.pdf", "32_two_invoices_one_file.pdf"]
    desk.mails[1] = message(*((n, pdf(n)) for n in names))
    assert desk.check() == dict.fromkeys(names, "processed")
    assert len(storage.list_results(desk.db)) == 5  # the last file holds two


def test_an_email_with_very_many_pdfs_drops_none(desk, monkeypatch):
    monkeypatch.setattr(inbox, "MAX_PDFS_PER_EMAIL", 1)
    desk.mails[1] = message(("a.pdf", pdf("01_clean_laptops.pdf")), ("b.pdf", pdf("03_different_layout.pdf")))
    assert desk.check() == {"a.pdf": "processed", "b.pdf": "failed"}
    (_, extra), = inbox.with_state(inbox.emails(desk.db), "failed")
    inbox.process_anyway(extra["id"], desk.db)
    assert desk.check()["b.pdf"] == "processed"


def test_an_email_with_two_invoices_in_one_pdf(desk):
    desk.mails[1] = message(("both.pdf", pdf("32_two_invoices_one_file.pdf")))
    desk.check()
    assert len(inbox.emails(desk.db)[0]["files"][0]["run_ids"]) == 2
    assert all(r["email"]["sender"] == SUPPLIER for r in storage.list_results(desk.db))


def test_two_checkers_do_not_read_a_file_twice(desk):
    desk.mails[1] = message(("a.pdf", pdf("01_clean_laptops.pdf")))

    def meanwhile(content):
        inbox.work(documents.find, documents.save, desk.db, classify=lambda _: pytest.fail("read twice"))
        return None
    assert desk.check(classify=meanwhile) == {"a.pdf": "processed"}


def test_clearing_the_history_keeps_waiting_files(desk):
    desk.mails.update({1: message(("a.pdf", pdf("01_clean_laptops.pdf"))), 2: message(("b.pdf", pdf("03_different_layout.pdf")), sender=STRANGER)})
    desk.check()
    storage.clear(desk.db)
    documents.clear(keep=inbox.kept_hashes(desk.db))
    assert desk.check() == {"a.pdf": "processed", "b.pdf": "new"} and storage.list_results(desk.db) == []
    inbox.allow_sender(STRANGER, desk.db)
    assert desk.check()["b.pdf"] == "processed"


# --- Sorting with Claude ---


@pytest.mark.parametrize("answer, kind, stop, result", [
    ("yes", "invoice", "end_turn", None), ("unclear", "other document", "end_turn", None), ("no", "quotation", "end_turn", "quotation"),
    ("yes", "delivery note", "end_turn", None), ("no", "quotation", "refusal", None)])
def test_only_a_clear_no_is_skipped(answer, kind, stop, result):
    reply = SimpleNamespace(stop_reason=stop, parsed_output=Sorting(contains_invoice=answer, document_type=kind))
    client = SimpleNamespace(messages=SimpleNamespace(parse=lambda **_: reply))
    assert classify_document(pdf("01_clean_laptops.pdf"), client) == result


def test_the_request_that_is_sent_to_claude():
    """Through the real SDK, to a web server inside the test."""
    sent = []

    class Claude(BaseHTTPRequestHandler):
        def do_POST(self):
            sent.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps({
                "id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "stop_reason": "end_turn",
                "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
                "content": [{"type": "text", "text": '{"contains_invoice": "no", "document_type": "contract"}'}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Claude) as listener:
        threading.Thread(target=listener.serve_forever, daemon=True).start()
        client = anthropic.Anthropic(api_key="test", base_url=f"http://127.0.0.1:{listener.server_port}", max_retries=0)
        assert classify_document(pdf("01_clean_laptops.pdf"), client) == "contract"
        listener.shutdown()
    assert sent[0]["model"] == "claude-haiku-5-5" and sent[0]["output_config"]["effort"] == "low"
    assert sent[0]["output_config"]["format"]["type"] == "json_schema"


# --- The background checker and the page ---


def test_the_page_accounts_for_every_pdf(app, desk, monkeypatch):  # noqa: F811
    """A file that was uploaded before must not seem to be missing from the email."""
    monkeypatch.setattr(storage, "DEFAULT_DB", desk.db)
    monkeypatch.setattr(watcher, "current", lambda: None)
    first = process("up.pdf", pdf("01_clean_laptops.pdf"), extract=reader(SAMPLES["01_clean_laptops.pdf"]), db=desk.db)
    desk.mails[1] = message(("a.pdf", pdf("01_clean_laptops.pdf")), ("b.pdf", pdf("03_different_layout.pdf")), ("q.pdf", pdf("15_not_an_invoice.pdf")))
    desk.check()
    app.switch_page(shell.PROCESS).run()
    assert "Process again" not in [b.label for b in app.button]  # the activity opens on request
    app.session_state["show_activity"] = True  # what the Email activity button does
    app.run()
    assert not app.exception
    text = " ".join(m.value for m in app.markdown).replace("\\", "")
    assert "already processed as an earlier invoice" in text and "Not an invoice: quotation" in text
    assert "Approved" not in text and text.count("Duplicate]") == 1  # the status is on its button, not in the line
    labels = [b.label for b in app.button]
    assert labels.count("Approved") == 2 and labels.count("Process again") == 3
    files = [f for e in inbox.emails(desk.db) for f in e["files"]]
    assert sorted(b.label.replace("\\", "") for b in app.button if (b.key or "").startswith("pdf_")) == sorted(f["name"] for f in files)
    app.button(key=f"pdf_{files[0]['id']}").click().run()
    assert not app.exception and any(b.key and b.key.startswith("out_peek_") for b in app.button)  # the PDF's own controls
    (_, done), = inbox.with_state(inbox.emails(desk.db), "processed")
    app.button(key=f"force_{done['id']}").click().run()
    assert not app.exception and [b.label for b in app.button].count("Process again") == 2  # queued now
    reads = len(desk.read)
    desk.check()
    assert desk.read[reads:] == ["b.pdf"]  # only the one that was asked for
    assert storage.list_results(desk.db)[0]["status"] != "approved"  # the second copy is caught as a duplicate


def test_the_checker_reports_problems_and_carries_on(desk, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_DB", desk.db)
    monkeypatch.setattr(inbox, "work", lambda *_: None)
    good, bad = (watcher.Watcher("ap@example.com", p, "imap.example") for p in ("abcdefgh", "wrong"))
    assert good.check() == watcher.EVERY and good.error is None and good.checked_at
    assert bad.check() == watcher.AFTER_REFUSED_SIGN_IN and "refused" in bad.error and not bad.checking


def test_setup_steps_are_shown_without_a_mailbox(app, monkeypatch):  # noqa: F811
    monkeypatch.setattr(watcher, "current", lambda: None)
    app.switch_page(shell.PROCESS).run()
    pick(app.button, "Connect a mailbox").click().run()
    assert not app.exception and "MAIL_APP_PASSWORD" in app.code[0].value


def test_the_page(app, desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(storage, "DEFAULT_DB", desk.db)
    woken = []
    fake = SimpleNamespace(address="ap@example.com", checking=False, checked_at=None, error=None, check_now=lambda: woken.append(1))
    monkeypatch.setattr(watcher, "current", lambda: fake)
    desk.mails.update({1: message(("a.pdf", pdf("01_clean_laptops.pdf")), ("q.pdf", pdf("15_not_an_invoice.pdf"))),
                       2: message(("b.pdf", pdf("03_different_layout.pdf")), sender=STRANGER), 3: message()})
    desk.check()
    app.switch_page(shell.PROCESS).run()
    assert not app.exception
    assert figures(app) == {"Emails received": "3", "Invoices found": "1", "In progress": "0"} and pick(app.button, "Process once")
    pick(app.button, "Always allow this sender").click().run()
    assert not app.exception and woken and STRANGER in inbox.approved_senders(desk.db)
    desk.check()
    app.run()
    assert figures(app)["Invoices found"] == "2" and "Process once" not in [b.label for b in app.button]
    app.switch_page(shell.SETTINGS).run()
    pick(app.text_area, "Approved senders, one per line").input("@gmail.com")
    pick(app.button, "Save email settings").click().run()
    assert "full addresses" in app.error[0].value and len(inbox.approved_senders(desk.db)) == 2
    app.switch_page(shell.PROCESS).run()
    assert "Pause" not in [b.label for b in app.button]
    inbox.set_enabled(False, desk.db)  # as left by an earlier version of the page
    app.run()
    assert pick(app.button, "Check now").disabled
    pick(app.button, "Resume").click().run()
    assert inbox.enabled(desk.db)
    pick(app.button, "Email activity").click().run()
    assert not app.exception and "Process again" in [b.label for b in app.button]
    pick(app.button, "Back to Invoice Intake").click().run()
    assert not app.exception and "Process again" not in [b.label for b in app.button]
    pick(app.button, "Email activity").click().run()
    next(b for b in app.button if (b.key or "").startswith("state_")).click().run()  # a status opens its invoice
    assert not app.exception and app.session_state["history_run"] and STRANGER in html(app)
