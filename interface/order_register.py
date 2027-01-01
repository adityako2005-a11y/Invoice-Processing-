"""The list on the Purchase Orders page, laid out like the invoice list: ten to a page, each row to open, tick and export."""

import csv
import io
from collections import Counter
from html import escape

import streamlit as st

from . import charts, shell
from .recent import ROWS_OPEN, _tag
from .text import day, money, plain

PAGE_SIZE = 10
OPEN, INVOICES, SUPPLIER = "Open order", "See its invoices", "Show this vendor only"
TONES = {"open": "green", "on_hold": "orange", "closed": "gray", "cancelled": "red"}
# name: whether an order belongs, given what has been used of it. The order here is the order of the cards
CATEGORIES = {
    "All": lambda o, use: True,
    "Open": lambda o, use: o.status == "open",
    "Partly invoiced": lambda o, use: use["billed"] > 0 and use["remaining"] > 0,
    "Fully used": lambda o, use: use["remaining"] <= 0,
    "Cancelled": lambda o, use: o.status == "cancelled",
    "Closed": lambda o, use: o.status == "closed",
    "On hold": lambda o, use: o.status == "on_hold",
}
# name: (key given the order and what has been used of it, largest first)
SORTS = {
    "PO number": (lambda o, use: o.po_number, False),
    "Most used": (lambda o, use: use["share"], True),
    "Largest amount": (lambda o, use: o.total, True),
    "Latest PO date": (lambda o, use: o.po_date, True),
}


def word(status: str) -> str:
    return status.replace("_", " ").capitalize()


def counts(orders: list, uses: dict) -> dict[str, int]:
    """How many orders are in each category. An order can be in several."""
    return {name: sum(test(o, uses[o.po_number]) for o in orders) for name, test in CATEGORIES.items()}


def shares(orders: list, uses: dict) -> dict[str, int]:
    """Every order counted once, for the pie chart: open orders by how much is invoiced, the rest by status."""
    found = dict.fromkeys(charts.ORDER_COLOURS, 0)
    for o in orders:
        use = uses[o.po_number]
        used = "fully used" if use["remaining"] <= 0 else "partly invoiced" if use["billed"] > 0 else "not invoiced"
        found[f"Open, {used}" if o.status == "open" else word(o.status)] += 1
    return {name: count for name, count in found.items() if count}


def card(name: str, count: int) -> str:
    return f"**{count}** {'Total orders' if name == 'All' else name}"


def authorised(orders: list) -> str:
    """The value of every order that is not cancelled, by currency."""
    totals = Counter()
    for o in orders:
        if o.status != "cancelled":
            totals[o.currency] += o.total
    return " + ".join(money(v, c, False) for c, v in totals.items())


def _columns() -> str:
    return ('<div class="regrow orders head"><span class="who">Vendor</span><span class="when">PO date</span>'
            '<span class="sum">PO amount</span><span class="sum">Invoiced</span><span class="sum">Remaining</span>'
            '<span class="used">Utilisation</span><span class="state">Status</span></div>')


def _row(order, vendor: str, use: dict) -> str:
    name, share = escape(vendor), use["share"]
    return (f'<div class="regrow orders" title="Open this order"><span class="who" title="{name}">{name}</span><span class="when">{escape(day(order.po_date) or "–")}</span>'
            f'<span class="sum">{money(order.total, order.currency, False)}</span><span class="sum">{money(use["billed"], order.currency, False)}</span>'
            f'<span class="sum">{money(use["remaining"], order.currency, False)}</span>'
            f'<span class="used"><i><b style="width:{min(max(share, 0), 1):.0%}"></b></i>{share:.0%}</span>'
            f'<span class="state">{_tag(word(order.status), TONES.get(order.status, "gray"))}</span></div>')


def _open(number: str) -> None:
    st.session_state["order"] = number


def _menu(number: str, vendor: str, key: str) -> None:
    chosen = st.session_state.get(key)
    if chosen == OPEN:
        _open(number)
    elif chosen == INVOICES:
        st.session_state["orders_to_invoices"] = number
    elif chosen == SUPPLIER:
        st.session_state["orders_vendor"] = [vendor]


def go_to_invoices() -> None:
    """A page cannot be switched from inside a callback, so the menu leaves a note and this follows it."""
    if number := st.session_state.pop("orders_to_invoices", None):
        for key in ("history_run", "history_vendor", "history_check"):
            st.session_state.pop(key, None)
        st.session_state.update(invoice_search=number, invoice_category="All", invoice_period="Any date")
        st.switch_page(shell.INVOICES)


def _pick_all(numbers: list[str]) -> None:
    for number in numbers:
        st.session_state[f"po_pick_{number}"] = st.session_state["po_pick_all"]


def ticked(orders: list) -> list:
    return [o for o in orders if st.session_state.get(f"po_pick_{o.po_number}")]


def show(orders: list, names: dict, uses: dict) -> None:
    pages = -(-len(orders) // PAGE_SIZE)
    if st.session_state.get("po_page", 1) > pages:  # a filter made the list shorter
        st.session_state["po_page"] = pages
    start = (st.session_state.get("po_page", 1) - 1) * PAGE_SIZE
    shown = orders[start:start + PAGE_SIZE]
    with st.container(key="reg_list", gap=None):
        with st.container(key="reg_columns", horizontal=True, vertical_alignment="center", gap="small"):
            st.checkbox("Select all on this page", key="po_pick_all", label_visibility="collapsed", on_change=_pick_all,
                        args=([o.po_number for o in shown],))
            st.html('<span class="invname lead">PO number</span>', width="content")
            st.html(_columns())
        for order in shown:
            number, vendor = order.po_number, names.get(order.vendor_id) or "Unknown supplier"
            with st.container(key=f"regline_{number}", horizontal=True, vertical_alignment="center", gap="small"):
                st.checkbox(f"Select {plain(number)}", key=f"po_pick_{number}", label_visibility="collapsed")
                st.button(plain(number), type="tertiary", key=f"po_open_{number}", width=84, help="Open this order",
                          on_click=_open, args=(number,))
                st.html(_row(order, vendor, uses[number]))
                key = f"po_menu_{number}"
                st.menu_button("More", [OPEN, *([INVOICES] if uses[number]["runs"] else []), SUPPLIER], key=key,
                               type="tertiary", icon=":material/more_horiz:", on_click=_menu, args=(number, vendor, key))
    st.html(ROWS_OPEN, unsafe_allow_javascript=True)
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute", key="reg_foot"):
        chosen = len(ticked(orders))
        st.caption(f"{start + 1} to {start + len(shown)} of {len(orders)} orders" + (f", {chosen} selected" if chosen else ""), width="content")
        if pages > 1:
            st.pagination(pages, key="po_page")


def export(shown: list, names: dict, uses: dict) -> tuple[str, bytes]:
    """The button's label and file: the ticked rows if there are any, otherwise everything listed."""
    def safe(value):  # a supplier's text must not run as a formula
        return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") else value

    chosen = ticked(shown)
    out = io.StringIO()
    rows = csv.writer(out)
    rows.writerow(["PO number", "Vendor", "PO date", "Status", "PO amount", "Invoiced", "Remaining", "Utilisation %", "Currency"])
    for o in chosen or shown:
        use = uses[o.po_number]
        rows.writerow([safe(v) for v in (o.po_number, names.get(o.vendor_id), o.po_date, word(o.status), o.total,
                                         use["billed"], use["remaining"], round(use["share"] * 100), o.currency)])
    return (f"Export {len(chosen)} selected" if chosen else "Export"), out.getvalue().encode("utf-8-sig")
