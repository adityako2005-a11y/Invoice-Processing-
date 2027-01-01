"""What happens to emails: who may send, which attachments are invoices, and what became of each one."""

import json
import re
from datetime import datetime, timedelta, timezone

from . import storage
from .database import Database, connect
from .extraction import ExtractionError, classify_document
from .intake import FileRejected, inspect_pdf
from .mailbox import Email, Mailbox
from .pipeline import process
from .policy import MAX_FILE_BYTES, Status
from .settings import read as _setting, write as _set

LOOK_BACK_DAYS = 30
MAX_ATTEMPTS = 5
MAX_PDFS_PER_EMAIL = 50  # any more wait for a person, so one email cannot fill the queue
PUBLIC_DOMAINS = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "yahoo.co.in",
                  "icloud.com", "rediffmail.com", "proton.me", "protonmail.com", "aol.com", "zoho.com", "gmx.com"}

# held: '' when its PDFs may be read, else 'sender' (not approved) or 'forged'
# state: new, reading, processed, skipped, unopened, failed or dismissed


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _query(db: Database, sql: str, values=()) -> list[dict]:
    with connect(db) as connection:
        return [dict(row) for row in connection.execute(sql, values).fetchall()]


def _change(db: Database, sql: str, values=()) -> int:
    """How many rows were changed."""
    with connect(db) as connection:
        return connection.execute(sql, values).rowcount


# --- Settings ---


def enabled(db: Database) -> bool:
    return _setting("enabled", True, db)


def set_enabled(on: bool, db: Database) -> None:
    _set("enabled", on, db)


def anyone_may_send(db: Database) -> bool:
    """If not, only approved senders are processed without asking."""
    return _setting("anyone", True, db)


def set_anyone_may_send(on: bool, db: Database) -> None:
    _set("anyone", on, db)
    _release(db)


def approved_senders(db: Database) -> list[str]:
    """Full addresses, or '@company.com' for everyone at a company."""
    return _setting("senders", [], db)


def set_approved_senders(entries: list[str], db: Database) -> None:
    """Raises ValueError and changes nothing if an entry is not usable."""
    cleaned = list(dict.fromkeys(e.strip().lower() for e in entries if e.strip()))
    for entry in cleaned:
        if not re.fullmatch(r"[^@\s,;<>]*@[^@\s,;<>]+\.[^@\s,;<>.]+", entry):
            raise ValueError(f"'{entry}' is not an email address, or a company such as @example.com.")
        if entry.startswith("@") and entry[1:] in PUBLIC_DOMAINS:
            raise ValueError(f"Anyone can have a {entry[1:]} address, so enter full addresses there.")
    _set("senders", cleaned, db)
    _release(db)


def _release(db: Database) -> None:
    """Lets waiting emails through if the settings now allow their sender."""
    anyone, approved = anyone_may_send(db), approved_senders(db)
    for email in _query(db, "SELECT id, sender FROM emails WHERE held = 'sender'"):
        if anyone or is_approved(email["sender"], approved):
            _change(db, "UPDATE emails SET held = '' WHERE id = ?", (email["id"],))


def is_approved(sender: str, approved: list[str]) -> bool:
    return bool(sender) and (sender in approved or "@" + sender.rpartition("@")[2] in approved)


# --- What is stored ---


def emails(db: Database) -> list[dict]:
    """Newest first, each with its PDF attachments."""
    found = _query(db, "SELECT * FROM emails ORDER BY received_at DESC, id DESC")
    files: dict[int, list] = {}
    for item in _query(db, "SELECT * FROM attachments ORDER BY id"):
        files.setdefault(item["email_id"], []).append({**item, "run_ids": json.loads(item["run_ids"])})
    return [{**e, "others": json.loads(e["others"]), "files": files.get(e["id"], [])} for e in found]


def held(found: list[dict]) -> list[dict]:
    """Emails with PDFs that wait for a person to accept the sender."""
    return [e for e in found if e["held"] and any(f["state"] == "new" for f in e["files"])]


def with_state(found: list[dict], *states: str) -> list[tuple[dict, dict]]:
    return [(e, f) for e in found for f in e["files"] if f["state"] in states]


def kept_hashes(db: Database) -> set[str]:
    """PDFs that may still be processed, so their copies must stay when the history is cleared."""
    return {r["file_hash"] for r in _query(db, "SELECT file_hash FROM attachments WHERE state NOT IN ('processed', 'dismissed')")}


# --- What a person can do ---


def allow_sender(sender: str, db: Database) -> None:
    set_approved_senders([*approved_senders(db), sender], db)


def accept_email(email_id: int, db: Database) -> None:
    """Read this email's PDFs, without approving the sender for later."""
    _change(db, "UPDATE emails SET held = '' WHERE id = ?", (email_id,))


def dismiss_email(email_id: int, db: Database) -> None:
    _change(db, "UPDATE attachments SET state = 'dismissed' WHERE email_id = ? AND state = 'new'", (email_id,))


def dismiss(attachment_id: int, db: Database) -> None:
    _change(db, "UPDATE attachments SET state = 'dismissed' WHERE id = ? AND state != 'reading'", (attachment_id,))


def process_anyway(attachment_id: int, db: Database) -> None:
    """Read this PDF next, whatever became of it before."""
    _change(db, "UPDATE attachments SET state = 'new', forced = 1, attempts = 0, reason = '' "
                "WHERE id = ? AND state != 'reading'", (attachment_id,))


# --- Automatic work ---


def collect(mailbox: Mailbox, keep, db: Database) -> int:
    """Records emails not seen before and keeps their PDFs. Makes no paid calls. Returns how many were new."""
    known = {r["key"] for r in _query(db, "SELECT key FROM emails")}
    approved, count = None if anyone_may_send(db) else approved_senders(db), 0
    for uid in mailbox.uids((_now() - timedelta(days=LOOK_BACK_DAYS)).date()):
        if mailbox.key(uid) not in known and (email := mailbox.read(uid)):
            count += record(mailbox.key(uid), email, approved, keep, db)
    return count


def record(key: str, email: Email, approved: list[str] | None, keep, db: Database) -> bool:
    """`approved` is None when anyone may send."""
    files = [(name, keep(content), len(content) > MAX_FILE_BYTES) for name, content in email.pdfs]
    status = "forged" if email.forged else "" if approved is None or is_approved(email.sender, approved) else "sender"
    with connect(db) as connection:
        added = connection.execute(
            "INSERT INTO emails (key, sender, name, subject, received_at, held, others) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (key) DO NOTHING RETURNING id",
            (key, email.sender, email.name, email.subject, email.received_at, status, json.dumps(email.others))).fetchall()
        if not added:
            return False  # another copy of the app recorded it first
        for position, (name, file_hash, large) in enumerate(files):
            if large:
                state, reason = "unopened", f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB."
            elif position >= MAX_PDFS_PER_EMAIL:
                state, reason = "failed", f"The email has more than {MAX_PDFS_PER_EMAIL} PDFs, so this one was not read automatically."
            else:
                state, reason = "new", ""
            connection.execute("INSERT INTO attachments (email_id, name, file_hash, state, reason) VALUES (?, ?, ?, ?, ?)",
                               (added[0]["id"], name, file_hash, state, reason))
    return True


def work(find, keep, db: Database, stopped=lambda: False, classify=classify_document, run=process) -> None:
    """Handles every waiting PDF, oldest first. Stops early if Claude is unavailable."""
    _change(db, "UPDATE attachments SET state = 'new' WHERE state = 'reading' AND claimed_at < ?",
            (_stamp(_now() - timedelta(minutes=30)),))  # left behind when the app was closed
    done = set()
    while not stopped():
        waiting = [r for r in _query(db, "SELECT a.*, e.sender, e.subject, e.received_at FROM attachments a JOIN emails e "
                                         "ON e.id = a.email_id WHERE a.state = 'new' AND e.held = '' "
                                         "ORDER BY a.forced DESC, e.received_at, a.id") if r["id"] not in done]
        if not waiting:
            return
        item = waiting[0]
        done.add(item["id"])
        if not _change(db, "UPDATE attachments SET state = 'reading', claimed_at = ? WHERE id = ? AND state = 'new'",
                       (_stamp(_now()), item["id"])):
            continue  # another copy of the app took it
        try:
            state, reason, runs = _handle(item, find, keep, db, classify, run)
        except ExtractionError as error:  # leave this and the rest for the next check, however long Claude is away
            tries = item["attempts"] + error.about_file
            _change(db, "UPDATE attachments SET state = ?, reason = ?, attempts = ? WHERE id = ?",
                    ("failed" if tries >= MAX_ATTEMPTS else "new", str(error), tries, item["id"]))
            return
        except Exception as error:
            state, reason, runs = "failed", f"Unexpected problem: {error}", []
        _change(db, "UPDATE attachments SET state = ?, reason = ?, run_ids = ? WHERE id = ?",
                (state, reason, json.dumps(runs), item["id"]))


def _handle(item: dict, find, keep, db: Database, classify, run) -> tuple[str, str, list[str]]:
    content = find(item["file_hash"])
    if content is None:
        return "failed", "The saved copy of this PDF is gone. Ask for the email to be sent again.", []
    try:
        inspect_pdf(content)
    except FileRejected as error:
        return "unopened", str(error), []
    if not item["forced"]:
        earlier = next((r for r in storage.list_results(db) if r["file_hash"] == item["file_hash"]
                        and r["status"] in (Status.APPROVED, Status.PENDING_REVIEW)), None)
        if earlier:
            return "skipped", f"The same file was already processed as {earlier['run_id']}", []
    if not item["forced"] and (other := classify(content)):
        return "skipped", f"Not an invoice: {other}", []
    source = {"sender": item["sender"], "subject": item["subject"], "received_at": item["received_at"]}
    result = run(item["name"], content, db=db, keep=keep, source=source)
    runs = result.get("split_runs") or [result["run_id"]]
    if result["status"] == Status.PROCESSING_ERROR and len(runs) == 1:
        return "failed", result["message"], runs
    return "processed", "", runs
