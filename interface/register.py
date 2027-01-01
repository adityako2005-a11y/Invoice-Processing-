"""The list on the Invoices page: ten to a page, each row to open, tick and export."""

from html import escape

import streamlit as st

from apkit import settings, storage

from . import components, insight, tables
from .recent import KIND_TONES, OPEN, REVIEW, ROWS_OPEN, VENDOR, _amount, _name, _received, _status, _tag
from .text import plain

PAGE_SIZE = 10
SORTS = {
    "Newest first": (lambda r: (r["uploaded_at"], r["run_id"]), True), "Oldest first": (lambda r: (r["uploaded_at"], r["run_id"]), False),
    "Highest amount": (lambda r: insight.amount(r) or 0, True), "Lowest amount": (lambda r: insight.amount(r) or 0, False),
    "Invoice number": (lambda r: _name(r).lower(), False), "Vendor A to Z": (lambda r: insight.vendor(r).lower(), False)}


def _columns(currency: str | None) -> str:
    amount = "Amount" + (f" ({escape(currency)})" if currency else "")
    return (f'<div class="regrow invoices head"><span class="who">Vendor</span><span class="sum">{amount}</span><span class="state">Status</span>'
            '<span class="why">Exceptions</span><span class="po">PO</span><span class="when" title="UTC">Received</span><span class="via"><span class="long">Method of receipt</span><span class="short">Receipt</span></span></div>')


def _first_kind(run: dict) -> str:
    """One label and a count of the rest, so a row stays one line. All of them show on hover."""
    kinds = insight.exceptions(run)
    if not kinds:
        return '<span class="why"><span class="none">–</span></span>'
    more = f'<span class="tag gray">+{len(kinds) - 1}</span>' if len(kinds) > 1 else ""
    return f'<span class="why" title="{escape(", ".join(kinds))}">{_tag(kinds[0], KIND_TONES.get(kinds[0], "gray"))}{more}</span>'


def _row(run: dict, single: bool) -> str:
    if run.get("email"):
        method = f"{components.icon('inbox')}Mail"
    else:
        method = f'{components.icon("file")}<span class="long">Externally uploaded</span><span class="short">Uploaded</span>'
    vendor, order = escape(insight.vendor(run)), escape(insight.matched(run) or "–")
    return (f'<div class="regrow invoices" title="Open this invoice"><span class="who" title="{vendor}">{vendor}</span><span class="sum">{_amount(run, single)}</span>'
            f'<span class="state">{_status(run)}</span>{_first_kind(run)}'
            f'<span class="po" title="{order}">{order}</span>'
            f'<span class="when" title="{run["uploaded_at"][:16].replace("T", " ")} UTC">{_received(run)}</span>'
            f'<span class="via" title="{escape(run["filename"])}">{method}</span></div>')


def _open(run_id: str) -> None:
    st.session_state["history_run"] = run_id


def _menu(run: dict, key: str) -> None:
    chosen = st.session_state.get(key)
    if chosen == OPEN:
        _open(run["run_id"])
    elif chosen == REVIEW:
        st.session_state["invoice_review"] = run["run_id"]
    elif chosen == VENDOR:
        st.session_state["history_vendor"] = [insight.vendor(run)]


def _pick_all(ids: list[str]) -> None:
    for run_id in ids:
        st.session_state[f"inv_pick_{run_id}"] = st.session_state["inv_pick_all"]


def ticked(rows: list[dict]) -> list[dict]:
    return [r for r in rows if st.session_state.get(f"inv_pick_{r['run_id']}")]


def show(rows: list[dict]) -> None:
    pages = -(-len(rows) // PAGE_SIZE)
    if st.session_state.get("inv_page", 1) > pages:  # a filter made the list shorter
        st.session_state["inv_page"] = pages
    start = (st.session_state.get("inv_page", 1) - 1) * PAGE_SIZE
    shown = rows[start:start + PAGE_SIZE]
    currencies = {insight.field(r, "currency") for r in rows} - {None}
    currency = currencies.pop() if len(currencies) == 1 else None
    with st.container(key="reg_list", gap=None):
        with st.container(key="reg_columns", horizontal=True, vertical_alignment="center", gap="small"):
            st.checkbox("Select all on this page", key="inv_pick_all", label_visibility="collapsed", on_change=_pick_all,
                        args=([r["run_id"] for r in shown],))
            st.html('<span class="invname lead">Invoice</span>', width="content")
            st.html(_columns(currency))
        for run in shown:
            run_id, name = run["run_id"], _name(run)
            with st.container(key=f"regline_{run_id}", horizontal=True, vertical_alignment="center", gap="small"):
                st.checkbox(f"Select {plain(name)}", key=f"inv_pick_{run_id}", label_visibility="collapsed")
                st.button(plain(name), type="tertiary", key=f"inv_open_{run_id}", width=118, help="Open this invoice",
                          on_click=_open, args=(run_id,))
                st.html(_row(run, bool(currency)))
                key = f"inv_menu_{run_id}"
                st.menu_button("More", [OPEN, *([REVIEW] if run["status"] == "pending_review" else []), VENDOR], key=key,
                               type="tertiary", icon=":material/more_horiz:", on_click=_menu, args=(run, key))
    st.html(ROWS_OPEN, unsafe_allow_javascript=True)
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute", key="reg_foot"):
        chosen = len(ticked(rows))
        st.caption(f"{start + 1} to {start + len(shown)} of {len(rows)} invoices" + (f", {chosen} selected" if chosen else ""), width="content")
        if pages > 1:
            st.pagination(pages, key="inv_page")


def export(shown: list[dict]) -> tuple[str, bytes]:
    """The button's label and file: the ticked rows if there are any, otherwise everything listed."""
    chosen = ticked(shown)
    return (f"Export {len(chosen)} selected" if chosen else "Export"), tables.export(chosen or shown, settings.load(storage.DEFAULT_DB).payment_days)
