"""The daily email that tells the finance team which invoices were approved. A person reviews and sends each one, and
the app itself never pays anyone.

Each invoice is claimed in the database before its email is sent, so it is never listed twice, even by two copies of
the app. If it cannot be known whether an email arrived, a person is asked: sending it again could cause a second payment.
"""

import re
import smtplib
import ssl
from datetime import datetime, time, timedelta, timezone
from email.message import EmailMessage
from typing import Callable

from pydantic import BaseModel, Field

from . import storage
from .database import Connection, Database, connect, locked
from .mailbox import MailError, SignInError
from .policy import Status
from .settings import get, put

INDIA = timezone(timedelta(hours=5, minutes=30), "IST")
GIVE_UP = timedelta(minutes=10)  # an email still "being sent" after this was interrupted
SENDING, SENT, UNCLEAR = "sending", "sent", "unclear"


class NotSent(MailError):
    """Nothing reached the mail server's outbox, so it is safe to try again."""


class Unclear(MailError):
    """The connection was lost while sending. The email may or may not have gone."""


class Changed(Exception):
    """What was reviewed is no longer what would be sent."""


class Options(BaseModel):
    """When the draft is ready. Nothing is sent at that time, a person is only reminded."""
    on: bool = False
    hour: int = Field(18, ge=0, le=23)
    minute: int = Field(0, ge=0, le=59)


def recipients(text: str | None) -> list[str]:
    """The addresses typed in, or none if any of them is not one."""
    found = list(dict.fromkeys(a.lower() for a in re.split(r"[,;\s]+", text or "") if a))
    return found if all(re.fullmatch(r"[^@<>]+@[^@<>]+\.[^@<>.]+", a) for a in found) else []


# --- Settings ---


def load(db: Database) -> Options:
    with connect(db) as connection:
        return Options(**get("finance", {}, connection))


def save(options: Options, now: datetime, db: Database) -> None:
    """The first reminder comes at the next chosen time."""
    with locked(db) as ledger:
        before, state = Options(**get("finance", {}, ledger)), get("finance_state", {}, ledger)
        state["since"] = _since(state, now)
        if options.on and (not before.on or (options.hour, options.minute) != (before.hour, before.minute)):
            state["slot"] = last_slot(now, options).isoformat()
        put("finance", options.model_dump(), ledger)
        put("finance_state", state, ledger)


def state(db: Database) -> dict:
    with connect(db) as connection:
        return get("finance_state", {}, connection)


def _since(state: dict, now: datetime) -> str:
    """Approvals count from the day this was first used, so an old history is not sent for payment."""
    midnight = now.astimezone(INDIA).replace(hour=0, minute=0, second=0, microsecond=0)
    return state.get("since") or midnight.astimezone(timezone.utc).isoformat(timespec="seconds")


def last_slot(now: datetime, options: Options) -> datetime:
    """The latest time, up to now, at which a draft was due."""
    local = now.astimezone(INDIA)
    slot = datetime.combine(local.date(), time(options.hour, options.minute), INDIA)
    return slot if slot <= local else slot - timedelta(days=1)


def ready(options: Options, state: dict, now: datetime) -> bool:
    """Whether the chosen time has passed since the last email."""
    slot = state.get("slot")
    return options.on and (not slot or datetime.fromisoformat(slot) < last_slot(now, options))


# --- Which invoices ---


def decided_at(run: dict) -> str:
    return (run.get("review") or {}).get("reviewed_at") or run["uploaded_at"]


def pending(history: list[dict], state: dict, now: datetime) -> list[dict]:
    """Approved and not yet reported, oldest decision first."""
    return sorted((r for r in history if r["status"] == Status.APPROVED and not r.get("finance")
                   and decided_at(r) >= _since(state, now)), key=decided_at)


def unclear(history: list[dict], now: datetime) -> list[dict]:
    """In an email that may not have arrived."""
    return [r for r in history if (f := r.get("finance")) and (
        f["state"] == UNCLEAR or (f["state"] == SENDING and now - datetime.fromisoformat(f["at"]) > GIVE_UP))]


def _mark(ledger: Connection, ids: set[str], mark: dict | None) -> None:
    for run in storage.read(ledger):
        if run["run_id"] in ids:
            storage.write(ledger, int(run["run_id"].rsplit("-", 1)[1]), {**run, "finance": mark})


def settle(arrived: bool, now: datetime, db: Database) -> None:
    """A person looked for an unclear email. If it never went, its invoices are in the next draft."""
    with locked(db) as ledger:
        runs = unclear(storage.read(ledger), now)
        for run in runs:
            _mark(ledger, {run["run_id"]}, {**run["finance"], "state": SENT} if arrived else None)


# --- Sending ---


def send_reviewed(to: list[str], ids: list[str], by: str, message: tuple[str, str, str], send: Callable, now: datetime, db: Database) -> None:
    """Sends the `message` a person reviewed, which lists the runs in `ids`. Raises MailError, or Changed if it is out of date."""
    if not to or not ids or not by.strip():
        raise ValueError("An address, a name and at least one invoice are needed.")
    mark = {"state": SENDING, "at": now.isoformat(timespec="seconds"), "to": to, "by": by.strip()}
    with locked(db) as ledger:
        state = get("finance_state", {}, ledger)
        if set(ids) - {r["run_id"] for r in pending(storage.read(ledger), state, now)}:
            raise Changed("This list has changed since you opened it, or someone has already sent it. Close it and open it again.")
        put("finance_state", {**state, "since": _since(state, now)}, ledger)
        _mark(ledger, set(ids), mark)

    def finish(mark: dict | None) -> None:
        with locked(db) as ledger:
            _mark(ledger, set(ids), mark)
            if mark and mark["state"] == SENT:
                slot = last_slot(now, Options(**get("finance", {}, ledger))).isoformat()
                put("finance_state", {**get("finance_state", {}, ledger), "slot": slot, "sent": {"at": mark["at"], "to": to, "count": len(ids)}}, ledger)

    try:
        send(to, *message)
    except Unclear:
        finish({**mark, "state": UNCLEAR})
        raise
    except Exception:  # nothing was sent, so the invoices stay in the draft
        finish(None)
        raise
    finish({**mark, "state": SENT})


def deliver(address: str, password: str, imap_server: str, to: list[str], subject: str, text: str, page: str) -> None:
    """Through the connected mailbox's own account. Raises NotSent, SignInError or Unclear."""
    server = re.sub(r"^imap\.", "smtp.", imap_server)
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = address.strip(), ", ".join(to), subject
    message.set_content(text)
    message.add_alternative(page, subtype="html")
    try:
        link = smtplib.SMTP_SSL(server, 465, timeout=30, context=ssl.create_default_context())
    except (OSError, smtplib.SMTPException) as error:
        raise NotSent(f"Could not connect to {server} to send the email. Some hosts block sending, such as Render's free plan.") from error
    try:
        try:
            link.login(address.strip(), password.replace(" ", ""))
        except smtplib.SMTPAuthenticationError as error:
            raise SignInError("The mail server refused the sign-in. Check the address and the app password.") from error
        except (OSError, smtplib.SMTPException) as error:
            raise NotSent(f"The connection to {server} was lost before sending.") from error
        try:
            refused = link.send_message(message)
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError) as error:
            raise NotSent(f"{server} refused the email. Check the finance address.") from error
        except (OSError, smtplib.SMTPException) as error:
            raise Unclear("The connection was lost while sending, so it may or may not have gone. Look in the mailbox's Sent folder, then answer under Settings, Email.") from error
        if refused:  # it did reach the others, so it is not sent again
            print(f"Finance email: {len(refused)} of {len(to)} addresses were refused")
    finally:
        try:
            link.quit()
        except (OSError, smtplib.SMTPException):
            pass
