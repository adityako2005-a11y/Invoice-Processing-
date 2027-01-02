"""Dashboard: how the process is performing."""

from collections import Counter
from datetime import date, datetime, timedelta, timezone

import streamlit as st

from apkit import settings, storage
from interface import charts, components, data, finance_panel, insight, order_register, shell
from interface.text import money

HEIGHT = 300
history = data.history()


def attention() -> None:
    """What to do next. Covers every waiting invoice, whatever period is chosen."""
    waiting = insight.waiting(history)
    with st.container(key="hero", horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        if not waiting:
            st.html(components.hero(0, "You are up to date", "No invoice is waiting for a decision."))
            return
        oldest = (datetime.now(timezone.utc).date() - min(date.fromisoformat(r["uploaded_at"][:10]) for r in waiting)).days
        st.html(components.hero(len(waiting), f"invoice{' needs' if len(waiting) == 1 else 's need'} a decision",
            f"Oldest waiting {oldest} day{'' if oldest == 1 else 's'}" if oldest > 0 else "All from today"))
        if st.button("Review now", type="primary", icon=":material/arrow_forward:", icon_position="right"):
            st.session_state.pop("queue_run", None)
            st.switch_page(shell.QUEUE)


def figures(runs: list[dict], share: dict) -> None:
    left, right = st.columns(2, gap="small")
    with left:
        attention()
    with right:
        slots = components.strip(3)
    components.tile(slots[0], "Automation rate", f"{share['automation']:.0%}",
                    help="Approved or rejected without a person, as a share of every run.")
    components.tile(slots[1], "Processed", len(runs))
    components.tile(slots[2], "Average time", "–" if share["seconds"] is None else f"{share['seconds']:.1f} s",
                    help=f"From {share['timed']} runs with a recorded time.")


def due_dates() -> None:
    """Covers every waiting invoice, whatever period is chosen. Approved ones are left out: the app cannot tell if they are paid."""
    if not insight.waiting(history):
        return
    terms = settings.load(storage.DEFAULT_DB).payment_days
    groups = insight.waiting_by_due(history, terms, datetime.now(timezone.utc).date())
    with st.card("Payment due dates", caption="Invoices waiting for review. All dates."
                 + (f" With no printed due date, {terms} days after the invoice date is used." if terms else "")):
        st.html(components.due_groups([{**g, "value": ", ".join(money(v, c, False) for c, v in sorted(g["values"].items())) or "–"} for g in groups]))
        urgent = next((g["name"] for g in groups if g["count"] and g["name"] in (insight.OVERDUE, insight.SOON)), None)
        if urgent and st.button("Review overdue invoices" if urgent == insight.OVERDUE else "Review invoices due in 7 days",
                                icon=":material/arrow_forward:", icon_position="right"):
            for key in ("queue_run", "queue_search", "queue_vendor", "queue_period", "queue_category"):  # nothing else hides them
                st.session_state.pop(key, None)
            st.session_state.update(queue_due=urgent, queue_sort="Due soonest")
            st.switch_page(shell.QUEUE)


def purchase_orders() -> None:
    """Where every order stands, whatever period is chosen."""
    try:
        _, orders = data.orders()
    except (OSError, ValueError):
        return  # the Purchase Orders page says what is wrong with the file
    if not orders:
        return
    counts = order_register.shares(orders, {o.po_number: insight.usage(o, history) for o in orders})
    value = order_register.authorised(orders)
    with st.card("Purchase orders", caption=f"{len(orders)} order{'' if len(orders) == 1 else 's'}"
                 + (f", {value} authorised without cancelled ones" if value else "") + ". All dates."):
        chart, key = st.columns(2, gap="medium", vertical_alignment="center")
        chart.altair_chart(charts.pie(counts, 240), alt="Purchase orders by status")
        with key:
            st.html(components.pie_key(counts, charts.ORDER_COLOURS))
            if st.button("View purchase orders", icon=":material/arrow_forward:", icon_position="right"):
                st.session_state.pop("order", None)
                st.switch_page(shell.ORDERS)


def by_vendor() -> None:
    """Covers every waiting invoice, like the figure at the top, whatever period is chosen."""
    with st.card("Under review by vendor", caption="Vendors with the most invoices waiting come first. All dates."):
        today = datetime.now(timezone.utc).date()
        rows = []
        for row in insight.waiting_by_vendor(history):
            days = (today - date.fromisoformat(row["since"][:10])).days
            rows.append({"vendor": row["vendor"], "count": row["count"],
                         "value": ", ".join(money(v, c, False) for c, v in sorted(row["values"].items())) or "Not read",
                         "waited": "Today" if days <= 0 else f"{days} day{'' if days == 1 else 's'}"})
        st.html(components.ranking(rows) if rows else components.empty_state("inbox", "Nothing under review", "No invoice is waiting."))


def panels(runs: list[dict], weekly: bool) -> None:
    with st.card("How invoices were handled"):
        st.html(components.flow(insight.flow(runs)))
    grid = st.grid(3, min_column_width=235)
    counts = {s: sum(r["status"] == s for r in runs) for s in insight.LABELS}
    if not counts["replaced"]:  # only worth a line once it has happened
        del counts["replaced"]
    with grid.cell(column_span=2), st.card("Processing trend", caption="Invoices per week" if weekly else "Invoices per day"):
        st.altair_chart(charts.trend(insight.trend(runs, weekly, least=7), weekly, HEIGHT), alt="Invoices per period by outcome")
        st.html(components.colour_key(counts))
    with grid.cell(), st.card("Outcomes", caption="Where each invoice stands now"):
        st.html(components.split(counts) + components.breakdown([(s, str(n), f"{n / len(runs):.0%}") for s, n in counts.items()]))
        values = Counter()
        for r in runs:
            if insight.amount(r) is not None:
                values[r["status"], insight.field(r, "currency") or ""] += insight.amount(r)
        rows = [(s, money(values[s, c], c, False), "") for s in insight.LABELS for c in sorted(c for status, c in values if status == s)]
        if rows:
            st.html('<h4 class="label">Value, including tax</h4>' + components.breakdown(rows))
    with st.card("Why invoices were stopped", caption="Invoices with each kind of problem. One can have several."):
        reasons = insight.exception_counts(runs)
        st.html(components.bars(reasons) if reasons else components.empty_state("inbox", "No exceptions", "Every invoice passed its checks."))
    purchase_orders()
    by_vendor()


PERIODS = {"All time": None, "Last 7 days": 7, "Last 30 days": 30, "Last 90 days": 90, "Choose dates": 0}


def period_picker(slot) -> tuple[date, date]:
    """First and last day to show, in UTC like the stored times."""
    today = datetime.now(timezone.utc).date()
    choice = slot.selectbox("Period (UTC)", list(PERIODS), key="dashboard_period", width=160, label_visibility="collapsed", persist_state="session")
    if choice == "Choose dates":
        dates = slot.date_input("Dates (UTC)", value=(), key="dashboard_dates", width=230, label_visibility="collapsed", persist_state="session")
        return (dates[0], dates[-1]) if dates else (date.min, date.max)
    days = PERIODS[choice]
    return (today - timedelta(days=days - 1), today) if days else (date.min, date.max)


slot = shell.header("Manage", "Dashboard", "Invoice volume, outcomes and how well the automation is working.")
if not history:
    st.html('<div class="panel">' + components.empty_state(
        "inbox", "No invoices processed yet", "Figures appear after the first invoice is analysed.") + "</div>")
    if st.button("Process an invoice", type="primary", icon=":material/upload_file:"):
        st.switch_page(shell.PROCESS)
    st.stop()
start, end = period_picker(slot)
finance_panel.notice()
period = [r for r in history if start <= date.fromisoformat(r["uploaded_at"][:10]) <= end]
if not period:
    st.html('<div class="panel">' + components.empty_state(
        "inbox", "No invoices in this period", "Choose a wider range of dates.") + "</div>")
    st.stop()
days = [date.fromisoformat(r["uploaded_at"][:10]) for r in period]
rates = insight.efficiency(period)
figures(period, rates)
due_dates()
panels(period, weekly=(max(days) - min(days)).days > 31)
