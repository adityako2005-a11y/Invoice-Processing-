"""Review Queue: find and resolve invoices that need a person."""

from datetime import date, datetime, timedelta, timezone

import streamlit as st

from apkit import settings, storage
from interface import components, data, insight, queue_register, record, shell, tables

terms, today = settings.load(storage.DEFAULT_DB).payment_days, datetime.now(timezone.utc).date()
SORTS = {
    "Due soonest": lambda r: insight.due_order(r, terms),
    "Oldest submitted": lambda r: r["uploaded_at"],
    "Newest submitted": lambda r: r["uploaded_at"],
    "Highest amount": lambda r: insight.amount(r) or 0,
    "Lowest amount": lambda r: insight.amount(r) or 0,
    "Latest invoice date": lambda r: insight.field(r, "invoice_date") or "",
}
PERIODS = {"Any date": None, "Last 7 days": 7, "Last 30 days": 30, "Last 90 days": 90}
DESCENDING = {"Newest submitted", "Highest amount", "Latest invoice date"}
SUBTITLE = "Investigate discrepancies and resolve invoices requiring manual verification."

pending = insight.waiting(data.history())
opened = next((r for r in pending if r["run_id"] == st.session_state.get("queue_run")), None)


def back() -> None:
    st.session_state.pop("queue_run", None)


def step(run_id: str) -> None:
    st.session_state["queue_run"] = run_id


def detail(run: dict) -> None:
    ids = [r["run_id"] for r in sorted(pending, key=SORTS["Due soonest"])]
    at = ids.index(run["run_id"])
    action = record.header(run, "Work", "Review Queue")
    action.button("Back to queue", icon=":material/arrow_back:", on_click=back, type="primary")
    if len(ids) > 1:
        action.button("Previous", icon=":material/chevron_left:", on_click=step, args=(ids[at - 1],), disabled=at == 0)
        action.button(f"Next ({at + 1} of {len(ids)})", icon=":material/chevron_right:", icon_position="right", on_click=step,
                      args=(ids[(at + 1) % len(ids)],), disabled=at == len(ids) - 1)
    record.show(run, "queue")


def listing() -> None:
    action = shell.header("Work", "Review Queue", SUBTITLE)
    if not pending:
        st.html('<div class="panel">' + components.empty_state(
            "inbox", "Nothing is waiting for review", "Invoices that need a person will appear here.") + "</div>")
        return
    belongs = queue_register.CATEGORIES
    counts = {name: sum(test(insight.exceptions(r)) for r in pending) for name, test in belongs.items()}
    # The totals are the category tabs too, so each figure appears once
    category = st.segmented_control("Category", list(belongs), default="All", required=True, key="queue_category",
                                    label_visibility="collapsed", persist_state="session", width="stretch",
                                    format_func=lambda c: f"**{counts[c]}** {'Awaiting review' if c == 'All' else c}")

    with st.container(key="queue_table", border=True, gap="small"):
        one, two, due, three, four = st.columns([2.6, 2, 1.7, 1.5, 2])
        words = one.text_input("Search", placeholder="Invoice number, vendor or PO", label_visibility="collapsed", icon=":material/search:",
                               key="queue_search", persist_state="session").strip().lower()
        vendors = two.multiselect("Vendor", sorted({insight.vendor(r) for r in pending}), key="queue_vendor", persist_state="session",
                                  label_visibility="collapsed", placeholder="All vendors")
        group = due.selectbox("Payment due", ["Any due date", *insight.DUE_GROUPS], key="queue_due", label_visibility="collapsed", persist_state="session")
        days = PERIODS[three.selectbox("Submitted", list(PERIODS), key="queue_period", label_visibility="collapsed", persist_state="session")]
        order = four.selectbox("Sort", list(SORTS), key="queue_sort", label_visibility="collapsed", persist_state="session",
                               format_func=lambda name: f"Sort: {name}")
        since = today - timedelta(days=days - 1) if days else date.min
        rows = [r for r in pending
                if belongs[category](insight.exceptions(r))
                and words in f"{insight.field(r, 'invoice_number') or ''} {insight.vendor(r)} {insight.matched(r) or ''}".lower()
                and (not vendors or insight.vendor(r) in vendors)
                and group in ("Any due date", insight.due_group(insight.due(r, terms), today))
                and date.fromisoformat(r["uploaded_at"][:10]) >= since]
        rows.sort(key=SORTS[order], reverse=order in DESCENDING)
        chosen = queue_register.ticked(rows)
        action.download_button(f"Export {len(chosen)} selected" if chosen else "Export", tables.export(chosen or rows, terms),
                               "review_queue.csv", "text/csv", icon=":material/download:", disabled=not rows,
                               help="The ticked invoices, or everything listed, as CSV.")
        action.button("Start reviewing", type="primary", icon=":material/arrow_forward:", icon_position="right", on_click=step,
                      args=(min(pending, key=SORTS["Due soonest"])["run_id"],),
                      help="Opens the invoice that is due first. Next then moves through the queue.")
        if not rows:
            st.html(components.empty_state("inbox", "No invoices match these filters", "Clear a filter to see more."))
            return
        queue_register.show(rows, terms, today)

if opened:
    detail(opened)
else:
    listing()
