"""Checks the inbox in the background for as long as the app is running."""

import threading
import time

from apkit import inbox, storage
from apkit.mailbox import Mailbox, MailError, SignInError

from . import documents

EVERY = 60  # seconds
AFTER_REFUSED_SIGN_IN = 15 * 60  # repeated failures can lock a mail account
NAME = "inbox-watcher"


class Watcher(threading.Thread):
    def __init__(self, address: str, password: str, server: str):
        super().__init__(name=NAME, daemon=True)
        self.login = (address, password, server)
        self.address, self.checking, self.checked_at, self.error = address, False, None, None
        self._wake, self._stop_asked = threading.Event(), threading.Event()

    def check_now(self) -> None:
        self._wake.set()

    def retire(self) -> None:
        self._stop_asked.set()
        self._wake.set()

    def check(self) -> int:
        """One round. Returns how long to wait before the next."""
        db, self.checking = storage.DEFAULT_DB, True
        try:
            with Mailbox(*self.login) as mailbox:
                inbox.collect(mailbox, documents.save, db)
            self.error, self.checked_at = None, time.time()
        except SignInError as error:
            self.error = str(error)
            return AFTER_REFUSED_SIGN_IN
        except MailError as error:
            self.error = f"{error} Trying again in a minute."
        except Exception as error:  # the thread must outlive any one problem
            self.error = f"Unexpected problem: {error}"
        finally:
            try:
                inbox.work(documents.find, documents.save, db, self._stop_asked.is_set)
            except Exception as error:
                self.error = f"Unexpected problem: {error}"
            self.checking = False
        return EVERY

    def run(self) -> None:
        while not self._stop_asked.is_set():
            self._wake.clear()
            try:
                pause = self.check() if inbox.enabled(storage.DEFAULT_DB) else EVERY
            except Exception as error:
                self.error, pause = f"Unexpected problem: {error}", EVERY
            self._wake.wait(pause)


_LOCK = threading.Lock()


def current() -> Watcher | None:
    """Found by name, because Streamlit reloads this module when its file changes."""
    return next((t for t in threading.enumerate() if t.name == NAME and not t._stop_asked.is_set()), None)


def start(address: str | None, password: str | None, server: str | None) -> None:
    """Called on every page load. Starts one watcher, and replaces it if the sign-in or this code has changed."""
    if not address or not password:
        return
    login = (address, password, server or "imap.gmail.com")
    with _LOCK:
        running = current()
        if running and running.login == login and isinstance(running, Watcher):
            return
        if running:
            running.retire()
        Watcher(*login).start()
