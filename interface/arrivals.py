"""The email side of the Invoice Intake page."""

import functools
import re
import time

import streamlit as st

from apkit import inbox, storage

from . import components, data, documents, insight, shell, viewer, watcher
from .text import day, money, plain, unnumbered

EMAILS_SHOWN, WAITING_SHOWN = 15, 5
REFRESH = 5  # seconds


def act(action, *args) -> None:
    """A button's work. The checker is woken, so the person does not wait for the next round."""
    action(*args, storage.DEFAULT_DB)
    if running := watcher.current():
        running.check_now()


def count(number: int, word: str) -> str:
    return f"{number} {word}{'' if number == 1 else 's'}"


def ago(moment: float | None) -> str:
    if moment is None:
        return "Not checked yet"
    seconds = int(time.time() - moment)
    return "Checked just now" if seconds < 10 else f"Checked {seconds} s ago" if seconds < 120 else f"Checked {seconds // 60} min ago"


def live(part) -> None:
    """Draws a part of the page, and draws it again every few seconds while a mailbox is connected."""
    first = [True]

    @functools.wraps(part)
    def draw() -> None:
        if first:
            first.clear()  # with the rest of the page, whose history is fresh
        else:
            data.refresh()
        part()

    st.fragment(draw, run_every=REFRESH if watcher.current() else None)()


# --- The mailbox ---


@st.dialog("Connect a mailbox")
def _connect() -> None:
    st.markdown("Use a Gmail account made only for invoices, not your personal one.\n"
                "1. Turn on **2-Step Verification** in that Google account.\n"
                "2. Create an **app password** at myaccount.google.com/apppasswords.\n"
                "3. Add these lines to `.streamlit/secrets.toml` (above any line in square brackets), then reload this page:")
    st.code('MAIL_ADDRESS = "your-invoices@gmail.com"\nMAIL_APP_PASSWORD = "the 16-letter app password"', language="toml")
    st.caption("The inbox is opened read-only, so no email is changed or deleted. For another provider that allows IMAP "
               "passwords, add MAIL_SERVER.")


def mailbox() -> None:
    """Whether email is being read, and what has come in."""
    running, db = watcher.current(), storage.DEFAULT_DB
    if not running:
        st.html(components.panel_head("From email", "Not connected"))
        st.html('<div class="mailempty">' + components.empty_state(
            "inbox", "No mailbox connected", "Connect one, and the invoices sent to it are read and checked automatically.") + "</div>")
        if st.button("Connect a mailbox", icon=":material/link:", width="stretch", key="mail_connect"):
            _connect()
        _activity_button(inbox.emails(db))  # email read earlier can still be traced
        return
    on, found = inbox.enabled(db), inbox.emails(db)
    queued = [f for e, f in inbox.with_state(found, "new", "reading") if not e["held"]]
    state = "Checking now" if running.checking else ago(running.checked_at)
    st.html(components.panel_head("From email", state if on else "Paused, nothing is read"))
    figures = (("Emails received", len(found)), ("Invoices found", sum(bool(r.get("email")) for r in data.history())), ("In progress", len(queued)))
    st.html(f'<div class="mailbox {"on" if on else "off"}"><p><span class="letter" aria-hidden="true"></span><i aria-hidden="true"></i><span>'
            "The inbox is checked every minute for emails with invoice PDFs attached.<br>"
            "Each invoice is read, matched to its purchase order and given a decision.</span></p>"
            "<dl>" + "".join(f"<div><dt>{label}</dt><dd>{n}</dd></div>" for label, n in figures) + "</dl></div>")
    if running.error:
        st.error(plain(running.error), icon=":material/error:")
    elif problem := next((f["reason"] for f in queued if f["reason"]), None):
        st.warning(f"{plain(problem)} Waiting to be tried again: {count(len(queued), 'PDF')}.", icon=":material/hourglass_top:")
    with st.container(horizontal=True, vertical_alignment="center", key="mail_actions", gap="xsmall"):
        st.button("Check now", icon=":material/refresh:", key="mail_check", disabled=not on, on_click=running.check_now)
        if not on:  # nothing here pauses reading; this is the way back for a mailbox that already is
            st.button("Resume", icon=":material/play_arrow:", key="mail_switch", on_click=act, args=(inbox.set_enabled, True))
        _activity_button(found)


# --- What arrived ---


def _about(email: dict) -> str:
    return f"**{plain(email['subject'] or '(no subject)')}**  \n:gray[{plain(email['sender'] or 'Unknown sender')}, {day(email['received_at'])}]"


def _attention(found: list[dict]) -> None:
    waiting, broken = inbox.held(found), inbox.with_state(found, "failed", "unopened")
    total = len(waiting) + len(broken)
    if not total:
        return
    with st.container(key="needs_you"), st.card("Needs you"):
        for email in waiting[:WAITING_SHOWN]:
            with st.container(border=True, horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
                why = ("This address failed the mail server's sender check, so it may be forged." if email["held"] == "forged"
                       else "This sender is not approved.")
                st.markdown(f"{_about(email)}  \n{why} Attached: {plain(', '.join(f['name'] for f in email['files']))}", width=430)
                with st.container(horizontal=True, horizontal_alignment="right", width="content", gap="xsmall"):
                    if email["held"] == "sender" and email["sender"]:
                        st.button("Always allow this sender", type="primary", key=f"allow_{email['id']}", on_click=act,
                                  args=(inbox.allow_sender, email["sender"]))
                    st.button("Process once", key=f"accept_{email['id']}", on_click=act, args=(inbox.accept_email, email["id"]))
                    st.button("Dismiss", type="tertiary", key=f"drop_{email['id']}", on_click=act, args=(inbox.dismiss_email, email["id"]))
        for email, file in broken[:max(WAITING_SHOWN - len(waiting), 0)]:
            with st.container(border=True, horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
                st.markdown(f"{_about(email)}  \n{plain(file['name'])}: {plain(unnumbered(file['reason']))}", width=430)
                with st.container(horizontal=True, horizontal_alignment="right", width="content", gap="xsmall"):
                    if file["state"] == "failed":
                        st.button("Try again", key=f"again_{file['id']}", on_click=act, args=(inbox.process_anyway, file["id"]))
                    st.button("Dismiss", type="tertiary", key=f"dismiss_{file['id']}", on_click=act, args=(inbox.dismiss, file["id"]))
        if total > WAITING_SHOWN:
            st.caption(f"{total - WAITING_SHOWN} more will show as these are dealt with.")


def _outcome(email: dict, file: dict, runs: dict[str, dict]) -> tuple[str, list[str]]:
    """A short line on what became of one PDF, and the runs whose status is shown beside it."""
    ids = [i for i in file["run_ids"] if i in runs]
    if file["state"] == "processed":
        return "; ".join(_summary(runs[i]) for i in ids) or "Processed, since cleared from the history", ids
    if file["state"] == "skipped":
        earlier = re.search(r"RUN-[\d-]*\d", file["reason"])
        return unnumbered(file["reason"]), [earlier[0]] if earlier and earlier[0] in runs else []
    if file["state"] in ("failed", "unopened"):
        return f"Needs you. {unnumbered(file['reason'])}", []
    if file["state"] == "new" and email["held"]:
        return "Needs you. The sender has not been accepted", []
    return {"new": "Waiting to be read", "reading": "Being read now", "dismissed": "Dismissed"}[file["state"]], []


def _summary(run: dict) -> str:
    """Why it was stopped, or else whose it is and for how much. The status itself is on the button beside it."""
    if run["status"] != "approved":
        if insight.duplicate_of(run):
            return "Repeats an invoice that was already processed"
        reason = components.headline(run)
        if reason != insight.LABELS[run["status"]] + ".":
            return reason.rstrip(".")
    value = insight.amount(run)
    return insight.vendor(run) + ("" if value is None else f", {money(value, insight.field(run, 'currency'))}")

def _repeated(file: dict, runs: dict[str, dict]) -> bool:
    """Whether this invoice was already processed before this email brought it."""
    return (file["state"] == "skipped" and "RUN-" in file["reason"]) or any(
        insight.duplicate_of(runs[i]) for i in file["run_ids"] if i in runs)


def _file_row(email: dict, file: dict, runs: dict[str, dict]) -> None:
    """The PDF's name opens the document, and each status opens the invoice it belongs to."""
    line, ids = _outcome(email, file, runs)
    text, right = st.columns([4, 3], vertical_alignment="center")
    with text.container(gap=None):
        with st.container(horizontal=True, vertical_alignment="center", gap="xsmall"):
            if st.button(plain(file["name"]), type="tertiary", key=f"pdf_{file['id']}", help="Open the PDF"):
                st.session_state["peek"] = (file["file_hash"], file["name"])
                st.rerun()  # the whole page: a pop-up drawn here would close when this part is next redrawn
            if _repeated(file, runs):
                st.markdown(":yellow-badge[:material/flag: Duplicate]", width="content")
            elif any(insight.corrects(runs[i]) for i in ids):
                st.markdown(":blue-badge[:material/edit_document: Corrected version]", width="content")
        st.markdown(f":gray[{plain(line)}]")
    buttons = right.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center")
    for run_id in ids:
        run = runs[run_id]
        buttons.button(insight.LABELS[run["status"]], key=f"state_{run['status']}_{file['id']}_{run_id}", icon=":material/open_in_new:",
                       help=f"Open invoice {plain(insight.field(run, 'invoice_number') or run['filename'])}",
                       on_click=st.session_state.update, args=({"recent_run": run_id},))
    asked = file["state"] == "new" and (file["forced"] or email["held"])  # already queued, or the sender comes first
    if file["state"] != "reading" and not asked:
        buttons.button("Process again", key=f"force_{file['id']}", type="tertiary", icon=":material/refresh:",
                       help="Process this PDF" + (" again" if file["run_ids"] else ""), on_click=act, args=(inbox.process_anyway, file["id"]))


def peek() -> None:
    """The PDF whose name was clicked, in a pop-up."""
    if chosen := st.session_state.pop("peek", None):
        file_hash, name = chosen
        if content := documents.find(file_hash):
            viewer.open_document(name, content)
        else:
            st.toast(f"The saved copy of {plain(name)} is gone.", icon=":material/error:")


def show_activity(show: bool) -> None:
    st.session_state["show_activity"] = show
    st.rerun()  # the whole page, which is replaced by the activity or comes back from it


def _activity_button(found: list[dict]) -> None:
    if found and st.button("Email activity", icon=":material/mail:", type="primary", key="activity_switch"):
        show_activity(True)


def activity() -> None:
    """Every PDF of every email, so none seems to be missing. It has the screen to itself, like an opened invoice."""
    if run_id := st.session_state.pop("recent_run", None):  # a status was clicked
        st.session_state["history_run"] = run_id
        st.switch_page(shell.INVOICES)
    found, history = inbox.emails(storage.DEFAULT_DB), data.history()
    _refresh_sidebar(found, history)
    runs = {r["run_id"]: r for r in history}
    with_pdfs, without = [e for e in found if e["files"]], [e for e in found if not e["files"]]
    st.caption(f"{count(len(found), 'email')}, {count(sum(len(e['files']) for e in found), 'PDF')}.")
    if not found:
        st.html(components.empty_state("inbox", "No emails yet", "Emails appear here once they arrive."))
    with st.container(key="email_activity", border=False):
        for email in with_pdfs[:EMAILS_SHOWN]:
            with st.container(border=True):
                st.markdown(_about(email))
                for file in email["files"]:
                    _file_row(email, file, runs)
        if len(with_pdfs) > EMAILS_SHOWN:
            st.caption(f"The latest {EMAILS_SHOWN} of {len(with_pdfs)} emails with PDFs.")
        if without:
            st.markdown("**No PDF attached**  \n" + "  \n".join(
                f":gray[{plain(e['subject'] or '(no subject)')}, from {plain(e['sender'] or 'unknown sender')}, {day(e['received_at'])}"
                f"{'. Other files: ' + plain(', '.join(e['others'])) if e['others'] else ''}]" for e in without[:EMAILS_SHOWN]))


def _refresh_sidebar(found: list[dict], history: list[dict]) -> None:
    """The sidebar shows these counts too, so a change in them redraws the whole page."""
    badges = (len(inbox.held(found)), len(inbox.with_state(found, "failed", "unopened")), len(insight.waiting(history)))
    if st.session_state.setdefault("inbox_badges", badges) != badges:
        st.session_state["inbox_badges"] = badges
        st.rerun()


def arrivals() -> None:
    """What from the mailbox needs a person."""
    found = inbox.emails(storage.DEFAULT_DB)
    _refresh_sidebar(found, data.history())
    _attention(found)
