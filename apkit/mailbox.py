"""Read emails from an IMAP inbox. The inbox is opened read-only, so nothing in it is changed."""

import email
import email.policy
import imaplib
import re
import ssl
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

MAX_EMAIL_BYTES = 50 * 1024 * 1024
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


class MailError(Exception):
    """The inbox could not be read. The message says why."""


class SignInError(MailError):
    """The address or app password was refused. Trying again at once would not help."""


@dataclass
class Email:
    sender: str  # lower case; empty if there is not exactly one
    name: str
    subject: str
    received_at: str
    pdfs: list[tuple[str, bytes]] = field(default_factory=list)
    others: list[str] = field(default_factory=list)  # names of attachments that are not PDFs
    forged: bool = False  # the receiving server says the sender address failed its checks


def parse(raw: bytes, received_at: str) -> Email:
    message = email.message_from_bytes(raw, policy=email.policy.default)
    addresses = message["From"].addresses if message["From"] else ()
    sender = addresses[0].addr_spec.lower() if len(addresses) == 1 else ""
    # Only the first of these headers was added by our own mail server. A sender can add others below it.
    verdict = str((message.get_all("Authentication-Results") or [""])[0])
    found = Email(sender, addresses[0].display_name if sender else "", " ".join(str(message["Subject"] or "").split()),
                  received_at, forged=bool(re.search(r"\bdmarc=fail\b", verdict, re.I)))
    for part in message.walk():  # goes into forwarded emails too
        name = part.get_filename()
        if part.is_multipart() or (not name and part.get_content_type() != "application/pdf"):
            continue
        name = re.split(r"[\\/]", " ".join((name or "attachment.pdf").split()))[-1][:120]
        content = part.get_payload(decode=True) or b""
        if name.lower().endswith(".pdf") or part.get_content_type() == "application/pdf" or content.startswith(b"%PDF"):
            found.pdfs.append((name, content))
        else:
            found.others.append(name)
    return found


class Mailbox:
    """Use as a context manager. Emails are named by `key`, which never refers to another email later."""

    def __init__(self, address: str, password: str, server: str = "imap.gmail.com"):
        self.address, self.server = address.strip(), server
        self._password = password.replace(" ", "")  # Google shows app passwords with spaces

    def __enter__(self):
        try:
            self._imap = imaplib.IMAP4_SSL(self.server, ssl_context=ssl.create_default_context(), timeout=30)
        except OSError as error:
            raise MailError(f"Could not connect to {self.server}.") from error
        try:
            self._imap.login(self.address, self._password)
        except imaplib.IMAP4.error as error:
            self._close()
            raise SignInError("The mail server refused the sign-in. Check the address and the app password.") from error
        except OSError as error:
            self._close()
            raise MailError(f"The connection to {self.server} was lost.") from error
        try:
            self._ask(self._imap.select, "INBOX", readonly=True)
            self._validity = (self._imap.response("UIDVALIDITY")[1] or [b"0"])[0].decode()
        except Exception:
            self._close()
            raise
        return self

    def __exit__(self, *_):
        self._close()

    def _close(self) -> None:
        try:
            self._imap.logout()
        except (OSError, imaplib.IMAP4.error):
            pass

    def _ask(self, command, *args, **options):
        try:
            answer, data = command(*args, **options)
        except (OSError, imaplib.IMAP4.error) as error:
            raise MailError(f"The connection to {self.server} was lost.") from error
        if answer != "OK":
            raise MailError(f"{self.server} did not answer as expected.")
        return data

    def key(self, uid: str) -> str:
        return f"{self.address.lower()}/{self._validity}/{uid}"

    def uids(self, since: date) -> list[str]:
        """Oldest first."""
        data = self._ask(self._imap.uid, "SEARCH", None, "SINCE", f"{since.day}-{MONTHS[since.month - 1]}-{since.year}")
        return [uid.decode() for uid in (data[0] or b"").split()]

    def read(self, uid: str) -> Email | None:
        """None if the email has gone. A message that is too large or damaged is returned without attachments."""
        about = self._ask(self._imap.uid, "FETCH", uid, "(RFC822.SIZE INTERNALDATE)")
        if not about or about[0] is None:
            return None
        line = about[0] if isinstance(about[0], bytes) else about[0][0]
        when = imaplib.Internaldate2tuple(line)
        moment = datetime.fromtimestamp(time.mktime(when), timezone.utc) if when else datetime.now(timezone.utc)
        received = moment.isoformat(timespec="seconds")
        size = re.search(rb"RFC822\.SIZE (\d+)", line)
        if size and int(size[1]) > MAX_EMAIL_BYTES:
            return Email("", "", "(email too large to read)", received)
        data = self._ask(self._imap.uid, "FETCH", uid, "(BODY.PEEK[])")
        raw = next((item[1] for item in data if isinstance(item, tuple)), None)
        if raw is None:
            return None
        try:
            return parse(raw, received)
        except Exception:  # the email package raises many types on malformed mail, and one must not stop the rest
            return Email("", "", "(email could not be read)", received)
