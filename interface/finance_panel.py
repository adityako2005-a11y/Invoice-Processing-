"""Reviewing and sending the daily finance email, and the reminder that it is ready. It is never sent without a person."""

from datetime import datetime, time, timezone
from html import escape

import streamlit as st

from apkit import finance, settings, storage

from . import components, data, finance_email, jobs, watcher
from .text import day, plain


def _local(stamp: str) -> str:
    when = datetime.fromisoformat(stamp).astimezone(finance.INDIA)
    return f"{day(when.date().isoformat())} at {when:%H:%M}"


def _count(runs: list) -> str:
    return f"{len(runs)} approved invoice{'' if len(runs) == 1 else 's'}"


@st.dialog("Daily email to finance", width="large")
def _review(runs: list[dict]) -> None:
    """The draft exactly as it will arrive. Only what is shown here is sent."""
    db, now, running = storage.DEFAULT_DB, datetime.now(timezone.utc), watcher.current()
    last = (finance.state(db).get("sent") or {}).get("to") or []
    st.caption("Check the address and every line. It is sent only when you press Send.")
    left, right = st.columns([3, 2])
    to = left.text_input("To", ", ".join(last), key="finance_to", placeholder="finance@yourcompany.com", help="Separate several addresses with commas.")
    by = right.text_input("Your name", key="finance_by")
    message = finance_email.write(runs, settings.load(db).payment_days, now)
    st.markdown(f"**From:** {plain(running.address) if running else 'no mailbox connected'}  \n**Subject:** {plain(message[0])}")
    st.html(f'<div class="mailpreview">{message[2]}</div>')
    addresses = finance.recipients(to)
    if last and addresses and set(addresses) - set(last):
        st.warning(f"The last one went to {plain(', '.join(last))}. Make sure the new address belongs to your finance team.")
    checked = st.checkbox("I have checked the address and the list", key="finance_checked")
    if not running:
        st.info("Connect a mailbox first. The Invoice Intake page shows how.")
    if not st.button("Send to finance", type="primary", icon=":material/send:", key="finance_send", disabled=not (checked and running)):
        return
    if not addresses:
        st.error("Enter the finance team's email address.")
    elif not by.strip():
        st.error("Enter your name. It is kept on the record of each invoice.")
    else:
        try:
            with st.spinner("Sending"):
                finance.send_reviewed(addresses, [r["run_id"] for r in runs], by, message,
                                      lambda *parts: finance.deliver(*running.login, *parts), now, db)
        except (finance.MailError, finance.Changed) as error:
            st.error(plain(error))
        else:
            jobs.notify(f"Sent to finance: {_count(runs)}")
            st.rerun()


def _button(runs: list[dict], key: str, label: str = "Review and send", about: str | None = None) -> None:
    if st.button(label, type="primary", icon=":material/mail:", key=key, disabled=not runs, help=about):
        st.session_state.pop("finance_checked", None)  # each draft is checked afresh
        _review(runs)


def button() -> None:
    """On the Invoices page: the same draft, at any time."""
    runs = finance.pending(data.history(), finance.state(storage.DEFAULT_DB), datetime.now(timezone.utc))
    _button(runs, "finance_review_invoices", f"Email finance ({len(runs)})" if runs else "Email finance",
            "Opens a draft that lists the approved invoices finance has not been told about" if runs else
            "Every invoice approved since this was first used has been sent to finance, or none has been approved yet")


def notice() -> None:
    """On the dashboard, once the chosen time has come and until the draft is sent."""
    db, now = storage.DEFAULT_DB, datetime.now(timezone.utc)
    runs = finance.pending(data.history(), finance.state(db), now)
    if not runs or not finance.ready(finance.load(db), finance.state(db), now):
        return
    with st.container(border=True, key="finance_notice", horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        st.html(f'<div class="advice">{components.icon("clock")}<div><small>Daily email to finance</small><b>{_count(runs)} ready to send</b>'
                f"<p>Total {escape(finance_email.totals(runs))}. Nothing is sent until you have reviewed it.</p></div></div>")
        _button(runs, "finance_review_notice")


def panel() -> None:
    """Under Settings, Email."""
    db, now, history = storage.DEFAULT_DB, datetime.now(timezone.utc), data.history()
    options, state = finance.load(db), finance.state(db)
    waiting, doubtful, last = finance.pending(history, state, now), finance.unclear(history, now), state.get("sent")
    with st.container(border=True, key="finance_panel"):
        st.markdown("#### Daily email to the finance team")
        st.caption("Lists every invoice approved since the last one, with its supplier, purchase order, due date and amount. You enter the "
                   "address and review the draft before it is sent from the connected mailbox. Nothing is paid by this app.")
        st.html(components.facts({"Waiting to be sent": _count(waiting) if waiting else "None",
                                  "Last email": f"{_local(last['at'])}, {last['count']} listed" if last else "None yet",
                                  "Last sent to": ", ".join(last["to"]) if last else "Nobody yet"}))
        if doubtful:
            st.warning(f"The connection was lost during the last email, which lists {_count(doubtful)}. Look in the mailbox's Sent "
                       "folder before sending again, because finance could pay twice.")
            with st.container(horizontal=True):
                for label, arrived, key in (("It was sent", True, "finance_arrived"), ("It was not sent", False, "finance_lost")):
                    if st.button(label, key=key):
                        finance.settle(arrived, now, db)
                        jobs.notify("Recorded as sent" if arrived else "They are in the next draft")
                        st.rerun()
        with st.container(horizontal=True, vertical_alignment="bottom"):
            at = st.time_input("Draft ready every day at (India time)", time(options.hour, options.minute), step=900, width=260)
            on = st.toggle("Remind me on the dashboard", options.on)
        with st.container(horizontal=True):
            _button(waiting, "finance_review")
            if st.button("Save reminder", key="finance_save"):
                finance.save(finance.Options(on=on, hour=at.hour, minute=at.minute), now, db)
                jobs.notify("Reminder saved")
                st.rerun()
