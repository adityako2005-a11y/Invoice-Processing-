"""One processed invoice in full: decision, comparison, review form, checks and record."""

import json
from datetime import datetime, timezone
from html import escape
from pathlib import Path
import re

import streamlit as st

from apkit import settings, storage
from apkit.review import AMOUNTS, ReviewError, review

from . import components, corrections, data, documents, insight, jobs, marks, shell, trace, vendor_email, viewer
from .text import day, due_in, money, plain


def header(result: dict, section: str, title: str):
    """The heading of an opened invoice, the same on every page. Returns the slot for the page's own buttons."""
    stopped = result["status"] != "approved"
    tags = "".join(f'<span class="tag red">{escape(kind)}</span>' for kind in insight.exceptions(result)) if stopped else ""
    received = result.get("uploaded_at")  # missing only if the history was cleared since
    subtitle = components.headline(result) if stopped or not received else f"Received {received[:16].replace('T', ' at ')} UTC."
    return shell.header(section, title, subtitle, trail=insight.field(result, "invoice_number") or result["filename"],
                        leaf="Invoice detail", tags=tags)


def show(result: dict, place: str, opens_on: str = "review") -> None:
    """The original PDF beside what was read from it, the findings and the decision. The same on every page that opens an
    invoice; `opens_on` ("fields" or "review") only picks the tab shown first."""
    st.html(components.summary(result, _due(result)))
    st.html(components.tracker(result))
    if split := components.order_split(result):
        st.html(split)
    content = documents.find(result["file_hash"])
    targets = marks.targets(result)
    listed = trace.fields(result) if result["invoice"] else []
    places = trace.owned(listed)
    with st.container(key="trace"):  # the lines from each field to the PDF are drawn over this
        left, right = st.columns([1, 1], gap="small")
        with left, st.container(key=f"document_{place}", border=True, gap="xsmall"):
            st.html(components.card_head("file", "Invoice document"))
            if content:
                viewer.viewer(result["filename"], content, place, marks=targets, numbers=components.numbering(result, targets),
                              fields=places, actions=True)
            else:
                viewer.missing()
        with right:
            _suggested(result, place)  # first, so the next step is seen before the detail
            if listed:
                _panel(result, place, content, listed, places, opens_on)
            else:  # nothing could be read
                _findings(result, place, narrow=True)
        if listed:
            st.html(trace.SCRIPT, unsafe_allow_javascript=True)
    with st.container(key=f"validation_{place}"):
        with st.expander("**Validation and audit** :gray[Every check, line and step behind this result]", expanded=True,
                         icon=":material/verified_user:"):
            _details(result, place)


def _due(result: dict) -> tuple[str, str] | None:
    """When a waiting invoice must be paid. Once decided, paying it happens outside this app."""
    terms = settings.load(storage.DEFAULT_DB).payment_days
    if result["status"] != "pending_review" or not (found := insight.due(result, terms)):
        return None
    return "Payment due" if found.printed else "Payment due (estimated)", due_in(found.on, datetime.now(timezone.utc).date())


def _panel(result: dict, place: str, content: bytes | None, listed: list, places: tuple, opens_on: str) -> None:
    """Every value that was read, each line item, and the review, one tab each."""
    pages = {}
    for i, page, *_ in documents.locate(content, tuple(t for _, t in places)) if content else []:
        pages.setdefault(places[i][0], page)
    names = ["Extracted fields", f"Line items ({sum(f.group == 'Lines' for f in listed)})", "Review and decision"]
    with st.container(key="tracepanel"):
        header, items, review_tab = st.tabs(names, key=f"tabs_{place}_{result['run_id']}", default=names[0 if opens_on == "fields" else 2])
        header.html((trace.note(documents.has_text(content)) if content else "") + trace.header_rows(listed, pages))
        items.html(trace.line_rows(listed, pages))
        with review_tab:
            _findings(result, place, narrow=True)


def _suggested(result: dict, place: str) -> None:
    """The next step for a waiting invoice, with the vendor email where one can be written."""
    if result["status"] not in ("pending_review", "rejected") or not result["invoice"]:
        return
    why, message = vendor_email.withheld(result), None
    if not why:
        message = vendor_email.draft(result)
    if result["status"] == "rejected" and not (why or message):
        return
    title, text = components.suggestion(result)
    if why:
        title, text = "Phone the supplier, using a number you already have", f"No vendor email is drafted, because {why}."
    with st.container(key=f"suggest_{place}", horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        st.html(f'<div class="advice">{components.icon("spark")}<div><small>Suggested action</small><b>{escape(title)}</b>'
                f"<p>{escape(text)}</p></div></div>")
        if message and st.button("Draft vendor email", type="primary", icon=":material/mail:",
                                 key=f"vendor_email_{place}_{result['run_id']}"):
            _compose(result, *message)


def _findings(result: dict, place: str, narrow: bool) -> None:
    """What was found, and the decision: made already, or the form to make it. `narrow` when it is beside the PDF."""
    st.html(components.decision(result))
    earlier = insight.duplicate_of(result)
    if earlier and any(r["run_id"] == earlier for r in data.history()) and st.button(
            "Open the earlier invoice", key=f"earlier_{place}_{result['run_id']}"):
        st.session_state["history_run"] = earlier
        st.switch_page(shell.INVOICES)
    if not (result["invoice"] or result.get("review")):
        return
    with st.container(key=f"verdict_{place}", border=True, gap="small"):
        st.html(components.card_head("gavel", "Decision"))
        if result.get("review"):
            _reviewed(result["review"], (result["invoice"] or {}).get("currency"))
        elif result["status"] == "pending_review":
            _form(result, place, narrow=narrow)
        else:
            st.html(components.settled(result))


@st.dialog("Vendor email", width="large")
def _compose(result: dict, subject: str, body: str) -> None:
    key = result["run_id"]
    st.caption("Check it before sending. Nothing is sent from this app.")
    to = st.text_input("To", (result.get("email") or {}).get("sender", ""), key=f"mail_to_{key}",
                       placeholder="supplier@example.com").strip()
    subject = st.text_input("Subject", subject, key=f"mail_subject_{key}")
    body = st.text_area("Message", body, height=340, key=f"mail_body_{key}")
    with st.container(horizontal=True, vertical_alignment="center"):
        st.link_button("Open in Gmail", vendor_email.gmail_link(to, subject, body), type="primary", icon=":material/open_in_new:")
        st.link_button("Open in email app", vendor_email.mail_link(to, subject, body), icon=":material/mail:")
    st.caption("After editing, click outside the box before opening, so the change is carried over.")


def _details(result: dict, place: str) -> None:
    invoice = result["invoice"]
    checks, lines, history = st.tabs(["Validation results", "Line items and PO", "Audit trail"])
    with checks:
        if result["checks"]:
            st.html(components.checks(result["checks"], invoice["currency"]))
        else:
            st.write("No checks were run, because processing stopped earlier.")
    with lines:
        if invoice:
            _lines(result)
        else:
            st.write("The invoice was not read.")
    with history:
        st.html(components.trail(result))
        kind = {True: "Scanned image", False: "Text PDF", None: "Unreadable"}[result["scanned"]]
        seconds = result.get("duration_seconds")
        st.html(components.facts({
            "File": result["filename"], "Type": kind, "Pages": result["page_count"],
            "Processing time": "Not recorded" if seconds is None else f"{seconds:.1f} s"}))
        if source := result.get("email"):
            st.html(components.facts({"Emailed by": source["sender"], "Email subject": source["subject"] or "(no subject)",
                                      "Email received": f"{day(source['received_at'])}, {source['received_at'][11:16]} UTC"}))
        st.caption(f"File fingerprint (SHA-256): {result['file_hash']}")
        st.download_button("Download full record (JSON)", json.dumps(result, indent=2), f"{Path(result['filename']).stem}.json",
                           "application/json", key=f"download_{place}", icon=":material/download:")


def _lines(result: dict) -> None:
    """What was read from the invoice beside the PO it is billed to, then the same comparison line by line."""
    invoice, order, parts = result["invoice"], result["purchase_order"], result.get("allocations") or []
    st.html('<h4 class="label">Invoice against purchase order</h4>'
            f'<div class="overview">{components.invoice_facts(result)}{components.po_rings(result)}</div>')
    if invoice["line_items"]:
        st.html('<h4 class="label">Line items</h4>' + components.line_comparison(
            invoice, order, parts, result.get("exchange_rate"), result["checks"]))
    for note in invoice["notes"]:
        st.info(f"Note from the document reader: {plain(note)}", icon=":material/sticky_note_2:")


def _reviewed(record: dict, currency: str | None) -> None:
    def shown(name, value):
        if value is None:
            return "not found"
        if isinstance(value, (int, float)):
            return money(value, currency) if name in AMOUNTS or name.endswith(("_unit_price", "_line_total", "_amount")) else f"{value:,.10g}"
        return day(value) if name in ("invoice_date", "due_date") else value

    with st.container(border=True):
        st.markdown(f"**Reviewed by {plain(record['reviewer'])}** on {day(record['reviewed_at'])} at "
                    f"{record['reviewed_at'][11:16]} UTC")
        for change in record["changes"]:
            name = change["field"]
            st.markdown(f"- {_label(name)} changed from **{plain(shown(name, change['from']))}** "
                        f"to **{plain(shown(name, change['to']))}**")
        before = record["system_decision"]
        st.caption(f"System decision before review: {insight.LABELS[before['status']]}. The reasons are in the audit trail.")


def _label(field: str) -> str:
    words = re.sub(r"\bid\b", "ID", re.sub(r"\bpo\b", "PO", field.replace("_", " ")))
    return words[0].upper() + words[1:]


def _form(run: dict, place: str, narrow: bool) -> None:
    invoice, key = run["invoice"], f"{place}_{run['run_id']}"
    try:
        vendors, orders = data.orders()
    except (OSError, ValueError) as error:
        st.error(f"Purchase orders are unavailable: {plain(error)}")
        return
    foreign = bool(invoice["document_type"] != "credit_note" and invoice["currency"] and any(
        p.currency != invoice["currency"] for p in orders if p.vendor_id == run["vendor_key"]))
    fixing = foreign or bool({"PO mismatch", "Missing or unclear data"} & set(insight.exceptions(run)))
    choices = ["Approve", "Reject", "Correct a value"]
    choice = st.radio("Decision", choices, index=2 if fixing else 0, key=f"choice_{key}", horizontal=True, label_visibility="collapsed")
    changed, emptied = {}, []
    if choice == "Correct a value":
        changed, emptied = corrections.form(run, vendors, orders, foreign, key)
    left, right = st.columns([2, 3] if narrow else [1, 3])
    reviewer = left.text_input("Your name", key=f"reviewer_{key}")
    reason = right.text_input("Reason (required)", key=f"reason_{key}", placeholder="Add a note for the audit trail")
    approve, reject = False, False
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        if choice == "Reject":
            reject = st.button("Reject invoice", type="primary", key=f"reject_{key}", icon=":material/close:")
        else:
            approve = st.button("Approve invoice" if choice == "Approve" else "Save and approve", type="primary",
                                key=f"approve_{key}", icon=":material/check:")
        st.caption("Approving runs every check again. A decision is final.")
    if not (approve or reject):
        return
    if approve and emptied:
        st.error(f"Enter a value for: {', '.join(emptied)}. Or remove it from the values to correct.")
        return
    try:
        updated = review(run["run_id"], reviewer, approve, reason, changed, db=storage.DEFAULT_DB)
    except ReviewError as error:
        st.error(plain(error))
        return
    if st.session_state.get("result", {}).get("run_id") == updated["run_id"]:
        st.session_state["result"] = updated
    jobs.notify(f"Decision saved: {insight.LABELS[updated['status']]}")
    st.rerun()
