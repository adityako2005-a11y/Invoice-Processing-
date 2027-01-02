"""Invoices: every invoice received, by category."""

from datetime import date, datetime, timedelta, timezone

import streamlit as st

from interface import components, data, finance_panel, insight, record, register, shell

PERIODS = {"Any date": None, "Last 7 days": 7, "Last 30 days": 30, "Last 90 days": 90}
history = data.history()
opened = next((r for r in history if r["run_id"] == st.session_state.get("history_run")), None)


def back() -> None:
    st.session_state.pop("history_run", None)


def listing() -> None:
    if run_id := st.session_state.pop("invoice_review", None):
        st.session_state["queue_run"] = run_id
        st.switch_page(shell.QUEUE)
    action = shell.header("Records", "Invoices", "Every invoice received, with its outcome.")
    if not history:
        st.html('<div class="panel">' + components.empty_state(
            "inbox", "No invoices yet", "Invoices appear here once they are uploaded or arrive by email.") + "</div>")
        if st.button("Process an invoice", type="primary"):
            st.switch_page(shell.PROCESS)
        return
    with action:
        finance_panel.button()
    counts = {name: sum(map(belongs, history)) for name, (_, belongs) in insight.CATEGORIES.items()}
    # The totals are the category tabs too, so each figure appears once
    category = st.segmented_control("Category", list(insight.CATEGORIES), default="All", required=True, key="invoice_category",
                                    label_visibility="collapsed", persist_state="session", width="stretch",
                                    format_func=lambda c: f"**{counts[c]}** {'Total invoices' if c == 'All' else c}")
    chosen = [r for r in history if insight.CATEGORIES[category][1](r)]

    with st.container(key="invoices_table", border=True, gap="small"):
        one, two, three, four, five = st.columns([2.4, 1.6, 1.7, 1.2, 1.5])
        words = one.text_input("Search", placeholder="Invoice, vendor, PO or file name", label_visibility="collapsed", icon=":material/search:",
                               key="invoice_search", persist_state="session").strip().lower()
        vendors = two.multiselect("Vendor", sorted({insight.vendor(r) for r in history}), key="history_vendor", persist_state="session",
                                  label_visibility="collapsed", placeholder="All vendors")
        names = sorted({insight.check_name(n) for r in history for n in insight.failed(r)})
        stopped = three.multiselect("Failed check", names, key="history_check", persist_state="session", label_visibility="collapsed",
                                    placeholder="Any failed check")
        days = PERIODS[four.selectbox("Received", list(PERIODS), key="invoice_period", label_visibility="collapsed", persist_state="session")]
        order = five.selectbox("Sort", list(register.SORTS), key="invoice_sort", label_visibility="collapsed", persist_state="session",
                               format_func=lambda name: f"Sort: {name}")
        since = datetime.now(timezone.utc).date() - timedelta(days=days - 1) if days else date.min
        shown = [r for r in chosen
                 if words in " ".join(str(v or "") for v in (
                     insight.field(r, "invoice_number"), insight.vendor(r), insight.matched(r), r["filename"])).lower()
                 and (not vendors or insight.vendor(r) in vendors)
                 and (not stopped or set(stopped) & {insight.check_name(n) for n in insight.failed(r)})
                 and date.fromisoformat(r["uploaded_at"][:10]) >= since]
        if not shown:
            st.html(components.empty_state("inbox", "Nothing here", "No invoice in this category matches the filters." if chosen
                                           else "No invoice is in this category."))
            return
        key, largest_first = register.SORTS[order]
        shown.sort(key=key, reverse=largest_first)
        label, file = register.export(shown)
        action.download_button(label, file, "invoices.csv", "text/csv", icon=":material/download:",
                               help="The ticked invoices, or everything listed, as CSV.")
        register.show(shown)

if opened:
    slot = record.header(opened, "Records", "Invoices")
    slot.button("Back to invoices", icon=":material/arrow_back:", on_click=back, type="primary")
    record.show(opened, "history")
else:
    listing()
