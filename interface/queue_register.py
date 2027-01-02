"""The list on the Review Queue page, laid out like the other two lists: ten to a page, to tick, export and open."""

from datetime import date, datetime, timezone
from html import escape

import streamlit as st

from apkit import followup

from . import insight
from .recent import _amount, _kinds, _name
from .text import day, due_in, plain

PAGE_SIZE = 10
REVIEW, VENDOR = "Review and decide", "Show this vendor only"
_NAMED = {"PO mismatch", "Missing or unclear data", "Vendor problem", "Amount discrepancy", "Duplicate invoice"}


def _has(kind: str):
    return lambda kinds: kind in kinds


# name: whether an invoice belongs, given its kinds of problem. The order here is the order of the cards
CATEGORIES = {
    "All": lambda kinds: True,
    "PO mismatch": _has("PO mismatch"),
    "Missing data": _has("Missing or unclear data"),
    "Vendor problem": _has("Vendor problem"),
    "Amount discrepancy": _has("Amount discrepancy"),
    "Duplicate": _has("Duplicate invoice"),
    "Other": lambda kinds: not _NAMED & set(kinds),
}


def _waited(run: dict) -> str:
    days = (datetime.now(timezone.utc) - datetime.fromisoformat(run["uploaded_at"])).days
    return "Today" if days < 1 else f"{days} day{'' if days == 1 else 's'}"


def _due(run: dict, terms: int, today: date) -> str:
    found = insight.due(run, terms)
    if not found:
        return '<span class="when due">–</span>'
    tone = {insight.OVERDUE: "over", insight.SOON: "soon"}.get(insight.due_group(found, today), "")
    source = "printed on the invoice" if found.printed else f"estimated, {terms} days after the invoice date"
    return (f'<span class="when due {tone}" title="Due {day(found.on.isoformat())}, {source}">'
            f'{due_in(found.on, today)}{"" if found.printed else "*"}</span>')


def _columns() -> str:
    return ('<div class="regrow queue head"><span class="who">Vendor</span><span class="sum">Amount</span>'
            '<span class="why">Exceptions</span><span class="po">Matched PO</span><span class="when">Payment due</span>'
            '<span class="when">Waiting</span></div>')


def _row(run: dict, single: bool, terms: int, today: date) -> str:
    vendor, order = escape(insight.vendor(run)), escape(insight.matched(run) or "–")
    return (f'<div class="regrow queue"><span class="who" title="{vendor}">{vendor}</span><span class="sum">{_amount(run, single)}</span>'
            f'<span class="why" title="{escape(", ".join(insight.exceptions(run)))}">{_kinds(run)}</span>'
            f'<span class="po" title="{order}">{order}</span>'
            f'{_due(run, terms, today)}'
            f'<span class="when" title="Submitted {run["uploaded_at"][:16].replace("T", " ")} UTC">{'<b class="onvendor" title="Waiting for the vendor to send a corrected invoice">Vendor</b>' if followup.waiting(run) else _waited(run)}</span></div>')


def _open(run_id: str) -> None:
    st.session_state["queue_run"] = run_id


def _menu(run: dict, key: str) -> None:
    if st.session_state.get(key) == REVIEW:
        _open(run["run_id"])
    elif st.session_state.get(key) == VENDOR:
        st.session_state["queue_vendor"] = [insight.vendor(run)]


def _pick_all(ids: list[str]) -> None:
    for run_id in ids:
        st.session_state[f"q_pick_{run_id}"] = st.session_state["q_pick_all"]


def ticked(rows: list[dict]) -> list[dict]:
    return [r for r in rows if st.session_state.get(f"q_pick_{r['run_id']}")]


def show(rows: list[dict], terms: int, today: date) -> None:
    pages = -(-len(rows) // PAGE_SIZE)
    if st.session_state.get("q_page", 1) > pages:  # a filter or a decision made the list shorter
        st.session_state["q_page"] = pages
    start = (st.session_state.get("q_page", 1) - 1) * PAGE_SIZE
    shown = rows[start:start + PAGE_SIZE]
    currencies = {insight.field(r, "currency") for r in rows} - {None}
    single = len(currencies) == 1
    # Rows share out the height of the window, within limits, so a short queue does not leave half the page bare
    st.html(f'<style>[class*="st-key-regline_"] {{ min-height: clamp(44px, calc((100vh - 440px) / {len(shown)}), 72px); }}</style>')
    with st.container(key="reg_list", gap=None):
        with st.container(key="reg_columns", horizontal=True, vertical_alignment="center", gap="small"):
            st.checkbox("Select all on this page", key="q_pick_all", label_visibility="collapsed", on_change=_pick_all,
                        args=([r["run_id"] for r in shown],))
            st.html('<span class="invname">Invoice</span>', width=118)
            st.html(_columns())
        for run in shown:
            run_id, name = run["run_id"], _name(run)
            with st.container(key=f"regline_{run_id}", horizontal=True, vertical_alignment="center", gap="small"):
                st.checkbox(f"Select {plain(name)}", key=f"q_pick_{run_id}", label_visibility="collapsed")
                st.button(plain(name), type="tertiary", key=f"q_open_{run_id}", width=118, help="Review this invoice",
                          on_click=_open, args=(run_id,))
                st.html(_row(run, single, terms, today))
                key = f"q_menu_{run_id}"
                st.menu_button("More", [REVIEW, VENDOR], key=key, type="tertiary", icon=":material/more_horiz:",
                               on_click=_menu, args=(run, key))
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute", key="reg_foot"):
        chosen = len(ticked(rows))
        st.caption(f"{start + 1} to {start + len(shown)} of {len(rows)} invoices" + (f", {chosen} selected" if chosen else "")
                   + ". One invoice can have more than one kind of problem."
                   + (f" \\* No due date is printed, so {terms} days after the invoice date." if any(
                       (found := insight.due(r, terms)) and not found.printed for r in shown) else ""), width="content")
        if pages > 1:
            st.pagination(pages, key="q_page")
