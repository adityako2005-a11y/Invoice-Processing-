"""The list on the Suppliers page, laid out like the invoice and purchase order lists."""

import csv
import io
from html import escape

import streamlit as st

from . import shell
from .recent import KIND_TONES, ROWS_OPEN, _tag
from .scorecard import SAME, UNLISTED, Card, gap_text
from .text import plain

PAGE_SIZE = 10
OPEN, INVOICES, ORDERS = "Open scorecard", "See its invoices", "See its purchase orders"
TONES = {"Approved": "green", "Unapproved": "orange", "Blocked": "red", UNLISTED: "gray"}
# The order here is the order of the cards
CATEGORIES = {
    "All": lambda c: True,
    "With invoices": lambda c: bool(c.runs),
    "Under review": lambda c: c.waiting > 0,
    "No problems": lambda c: c.first_time == 1,
    "Not approved": lambda c: c.status in ("Unapproved", "Blocked"),
    "Priced above order": lambda c: (c.gap or 0) >= SAME,
    "Not on list": lambda c: c.vendor is None,
}
SORTS = {
    "Most invoices": lambda c: (-len(c.runs), c.name.lower()),
    "Name A to Z": lambda c: c.name.lower(),
    "Fewest approved first time": lambda c: (2 if c.first_time is None else c.first_time, -len(c.runs), c.name.lower()),
    "Highest price difference": lambda c: (-c.gap if c.gap is not None else 1e9, c.name.lower()),
}


def label(name: str, count: int) -> str:
    return f"**{count}** {'Total suppliers' if name == 'All' else name}"


def _columns() -> str:
    return ('<div class="regrow suppliers head"><span class="state">Status</span><span class="sum">Invoices</span>'
            '<span class="used" title="Approved without a person">Approved first time</span>'
            '<span class="sum" title="Billed prices against the purchase orders">Price difference</span>'
            '<span class="why">Most common problem</span><span class="sum">Open orders</span></div>')


def _row(card: Card) -> str:
    share, problems = card.first_time, card.problems
    used = '<span class="used none">No invoices yet</span>' if share is None else (
        f'<span class="used"><i><b style="width:{share:.0%}"></b></i>{share:.0%}</span>')
    problem = '<span class="none">–</span>'
    if problems:
        kind, count = problems[0]
        problem = _tag(kind, KIND_TONES.get(kind, "gray")) + (f'<span class="tag gray">{count}</span>' if count > 1 else "")
    listed = escape(", ".join(f"{kind}: {count}" for kind, count in problems))
    return (f'<div class="regrow suppliers" title="Open this scorecard"><span class="state">{_tag(card.status, TONES[card.status])}</span>'
            f'<span class="sum">{len(card.runs)}</span>{used}<span class="sum">{gap_text(card.gap)}</span>'
            f'<span class="why" title="{listed}">{problem}</span><span class="sum">{len(card.open_orders)}</span></div>')


def _open(key: str) -> None:
    st.session_state["supplier"] = key


def follow(page: str, card: Card) -> None:
    """Leaves a note to open another page, because a page cannot be switched from inside a callback."""
    st.session_state["suppliers_to"] = (page, card.printed if page == shell.INVOICES else [card.name])


def go_on() -> None:
    """Follows that note, showing only this supplier."""
    page, names = st.session_state.pop("suppliers_to", (None, None))
    if page == shell.INVOICES:
        for key in ("history_run", "history_check", "invoice_search"):
            st.session_state.pop(key, None)
        st.session_state.update(history_vendor=names, invoice_category="All", invoice_period="Any date")
    elif page == shell.ORDERS:
        for key in ("order", "orders_search"):
            st.session_state.pop(key, None)
        st.session_state.update(orders_vendor=names, order_category="All")
    if page:
        st.switch_page(page)


def _menu(card: Card, key: str) -> None:
    chosen = st.session_state.get(key)
    if chosen == OPEN:
        _open(card.key)
    elif chosen:
        follow(shell.INVOICES if chosen == INVOICES else shell.ORDERS, card)


def _pick_all(keys: list[str]) -> None:
    for key in keys:
        st.session_state[f"sup_pick_{key}"] = st.session_state["sup_pick_all"]


def ticked(cards: list[Card]) -> list[Card]:
    return [c for c in cards if st.session_state.get(f"sup_pick_{c.key}")]


def show(cards: list[Card]) -> None:
    pages = -(-len(cards) // PAGE_SIZE)
    if st.session_state.get("sup_page", 1) > pages:  # a filter made the list shorter
        st.session_state["sup_page"] = pages
    start = (st.session_state.get("sup_page", 1) - 1) * PAGE_SIZE
    shown = cards[start:start + PAGE_SIZE]
    with st.container(key="reg_list", gap=None):
        with st.container(key="reg_columns", horizontal=True, vertical_alignment="center", gap="small"):
            st.checkbox("Select all on this page", key="sup_pick_all", label_visibility="collapsed", on_change=_pick_all,
                        args=([c.key for c in shown],))
            st.html('<span class="invname lead">Supplier</span>', width="content")
            st.html(_columns())
        for card in shown:
            with st.container(key=f"regline_{card.key}", horizontal=True, vertical_alignment="center", gap="small"):
                st.checkbox(f"Select {plain(card.name)}", key=f"sup_pick_{card.key}", label_visibility="collapsed")
                st.button(plain(card.name), type="tertiary", key=f"sup_open_{card.key}", width=196, help="Open this scorecard",
                          on_click=_open, args=(card.key,))
                st.html(_row(card))
                key = f"sup_menu_{card.key}"
                st.menu_button("More", [OPEN, *([INVOICES] if card.runs else []), *([ORDERS] if card.orders else [])], key=key,
                               type="tertiary", icon=":material/more_horiz:", on_click=_menu, args=(card, key))
    st.html(ROWS_OPEN, unsafe_allow_javascript=True)
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute", key="reg_foot"):
        chosen = len(ticked(cards))
        st.caption(f"{start + 1} to {start + len(shown)} of {len(cards)} suppliers" + (f", {chosen} selected" if chosen else ""), width="content")
        if pages > 1:
            st.pagination(pages, key="sup_page")


def export(shown: list[Card]) -> tuple[str, bytes]:
    """The button's label and file: the ticked rows if there are any, otherwise everything listed."""
    def safe(value):  # a supplier's text must not run as a formula
        return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") else value

    chosen = ticked(shown)
    out = io.StringIO()
    rows = csv.writer(out)
    rows.writerow(["Supplier", "Status", "Invoices", "Under review", "Approved first time %", "Price difference %", "Problems", "Open orders"])
    for c in chosen or shown:
        rows.writerow([safe(v) for v in (
            c.name, c.status, len(c.runs), c.waiting, None if c.first_time is None else round(c.first_time * 100),
            None if c.gap is None else round(c.gap * 100, 1), "; ".join(f"{kind}: {n}" for kind, n in c.problems), len(c.open_orders))])
    return (f"Export {len(chosen)} selected" if chosen else "Export"), out.getvalue().encode("utf-8-sig")
