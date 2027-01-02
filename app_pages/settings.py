"""Settings: company rules, email and data."""

import streamlit as st

from apkit import inbox, refdata, settings, storage
from apkit.database import is_postgres
from interface import components, data, documents, finance_panel, jobs, shell, tables, theme, watcher
from interface.text import plain

db = storage.DEFAULT_DB


def saved(message: str) -> None:
    jobs.notify(message)
    st.rerun()


def rules() -> None:
    now = settings.load(db)
    # not a form: the amount has to appear as soon as the limit is switched on
    with st.container(border=True, key="rules_panel"):
        st.markdown("#### When a person must decide")
        st.caption("These come on top of the fixed checks. They apply to invoices processed or approved from now on.")
        tolerance = st.number_input("Price and amount tolerance (%)", 0.0, 100.0, value=now.tolerance_percent, step=0.5, format="%.1f",
                                    width=320, help="How far above the purchase order a unit price or the total billed may be. "
                                    "Applies to every purchase order.")
        limited = st.toggle("Approval limit", now.approval_limit > 0,
                            help="When on, a person always decides on an invoice of this amount or more.")
        limit = 0.0  # 0 is how "off" is stored
        if limited:
            limit = st.number_input("A person decides from this total", 0.0, value=now.approval_limit or None, step=10000.0,
                                    format="%.2f", placeholder="Enter an amount", width=320,
                                    help="In the invoice's own currency. Credit notes are not affected.")
        named = st.toggle("Review every invoice that names no PO", now.require_po_number,
                           help="When off, such an invoice is matched automatically if exactly one open PO fits it.")
        terms = st.number_input("Payment terms when no due date is printed (days)", 0, 365, value=now.payment_days, step=5, width=320,
                                help="Counted from the invoice date, to order the review queue. It never changes a decision. "
                                "0 uses printed due dates only.")
        st.caption("A missing supplier GSTIN is judged by whether GST is charged and by the supplier's GST status, "
                   "whatever the amount. Record GST status in the purchase order spreadsheet.")
        if st.button("Save rules", type="primary"):
            if limited and not limit:
                st.error("Enter the approval limit amount, or switch the limit off.")
            else:
                settings.save(settings.Rules(tolerance_percent=tolerance, approval_limit=limit, require_po_number=named,
                                             payment_days=terms), db)
                saved("Approval rules saved")

def email() -> None:
    running = watcher.current()
    if not running:
        st.info("No mailbox is connected. The Invoice Intake page shows how to connect one. These settings apply once it is.")
    with st.form("mail_settings"):
        st.markdown("#### Invoices by email")
        anyone = st.toggle("Process email from anyone", inbox.anyone_may_send(db),
                           help="When off, email from senders not listed below waits for you.")
        senders = st.text_area("Approved senders, one per line", "\n".join(inbox.approved_senders(db)), height=130,
                               placeholder="billing@supplier.com\n@company.com",
                               help="Used only when the switch above is off. @company.com approves everyone at that company.")
        st.markdown("#### Emails to vendors")
        sender = st.text_input("Send vendor emails from", settings.send_from(db), placeholder="accounts@gmail.com", width=420,
                               help="Open in Gmail uses this account, if your browser is signed in to it. Use the connected "
                                    "mailbox, so that corrected invoices sent in reply are picked up.")
        if st.form_submit_button("Save email settings", type="primary"):
            try:
                settings.set_send_from(sender, db)
                inbox.set_approved_senders(senders.splitlines(), db)
            except ValueError as error:
                st.error(plain(error))
            else:
                inbox.set_anyone_may_send(anyone, db)
                if running:
                    running.check_now()
                saved("Email settings saved")


@st.dialog("Delete all invoice history?")
def reset(count: int) -> None:
    st.write(f"This deletes {count} runs and the kept PDF copies. Duplicate checks and PO balances start again. "
             "It cannot be undone.")
    if st.button("Delete all runs", type="primary", disabled=not st.checkbox("I understand")):
        storage.clear(db)
        documents.clear(keep=inbox.kept_hashes(db))
        for key in ("result", "history_run", "queue_run"):
            st.session_state.pop(key, None)
        saved("Invoice history deleted")


def stored() -> None:
    history = data.history()
    st.html(components.facts({
        "Invoices": str(len(history)), "Kept in": "PostgreSQL" if is_postgres(db) else "SQLite, on this computer",
        "Purchase orders": "Your uploaded spreadsheet" if refdata.upload_stamp() else "The sample spreadsheet"}))
    with st.container(horizontal=True):
        st.download_button("Export all invoices", tables.export(history, settings.load(db).payment_days), "invoices.csv", "text/csv", icon=":material/download:", disabled=not history)
        if st.button("Manage purchase orders"):
            st.switch_page(shell.ORDERS)
    with st.container(border=True, key="reset_panel"):
        st.markdown("#### Reset history")
        st.caption("Deletes every invoice and its PDF, for example before a demo. Purchase orders, email records and settings stay.")
        if st.button("Reset history", icon=":material/delete:", disabled=not history):
            reset(len(history))


def appearance() -> None:
    with st.container(border=True, key="look_panel"):
        st.markdown("#### Colours")
        st.caption("Changes at once, on every page. Only the colours differ.")
        st.session_state["colours"] = theme.chosen(db)
        st.radio("Colours", [theme.PASTEL, theme.SOLID, theme.DARK], key="colours", label_visibility="collapsed",
                 captions=["Soft tints with a deep green", "Full-strength colours with navy and a dark sidebar",
                                                                "Dark mode: light text on deep slate"],
                 on_change=lambda: theme.choose(st.session_state["colours"], db))


shell.header("Manage", "Settings", "Rules, email, data and appearance. Changes apply to everyone using this app.")
for tab, content in zip(st.tabs(["Approval rules", "Email", "Data", "Appearance"]), (rules, email, stored, appearance)):
    with tab:
        content()
        if content is email:
            finance_panel.panel()
