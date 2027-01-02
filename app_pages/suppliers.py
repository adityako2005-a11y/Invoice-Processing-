"""Suppliers: how each one's invoices have gone, and a scorecard for each."""

from collections import Counter

import streamlit as st

from apkit.rules import gst_status
from interface import components, data, insight, scorecard, shell, supplier_register, tables
from interface.order_register import word
from interface.text import day, money, plain


def back() -> None:
    st.session_state.pop("supplier", None)


def totals(values: Counter) -> str:
    return " + ".join(money(v, c, False) for c, v in sorted(values.items())) or "–"


def detail(card: scorecard.Card, history: list[dict]) -> None:
    count = len(card.runs)
    about = f"{card.status} supplier" if card.vendor else "Not on the vendor list"
    received = f"{count} invoice{'' if count == 1 else 's'} received" + (f", {card.waiting} under review" if card.waiting else "")
    action = shell.header("Records", "Suppliers", f"{about}. {received if count else 'No invoices yet'}.", trail=card.name, leaf="Scorecard")
    if count:
        action.button(supplier_register.INVOICES, icon=":material/description:", on_click=supplier_register.follow, args=(shell.INVOICES, card))
    action.button("Back to suppliers", icon=":material/arrow_back:", on_click=back, type="primary")

    uses = {o.po_number: insight.usage(o, history) for o in card.orders}
    left_on = Counter()
    for order in card.open_orders:
        left_on[order.currency] += uses[order.po_number]["remaining"]
    figures = components.strip(4)
    components.tile(figures[0], "Approved first time", "–" if card.first_time is None else f"{card.first_time:.0%}",
                    help=f"Approved without a person, from {count} received.")
    components.tile(figures[1], "Price difference", scorecard.gap_text(card.gap),
                    help="Billed unit prices against the purchase orders, weighted by quantity. Before tax and discounts. Duplicates are left out.")
    components.tile(figures[2], "Approved value", totals(scorecard.approved_value(card)), help="Including tax, less credit notes.")
    components.tile(figures[3], "Left on open orders", totals(left_on), help=f"{len(card.open_orders)} open. Including tax.")

    left, right = st.columns([5, 4], gap="medium")
    with left, st.card("Common problems", caption="Invoices with each kind of problem. One can have several.", height="stretch"):
        if card.problems:
            with st.container(key="supplier_problems"):  # one to a line, to fill the height of the record beside it
                st.html(components.bars(card.problems))
        else:
            st.html(components.empty_state("inbox", "No problems", "Every invoice passed its checks." if count else "No invoice has arrived yet."))
    with right, st.card("Supplier record", height="stretch"):
        vendor = card.vendor
        if vendor:
            st.html(components.facts({
                "Status": word(vendor.status), "GST status": word(gst_status(vendor)) if gst_status(vendor) else "Not recorded",
                "Tax ID": vendor.tax_id or "Not recorded",
                "Bank account": f"Ending {vendor.bank_account[-4:]}" if vendor.bank_account else "Not recorded",
                "Purchase orders": str(len(card.orders)), "Latest invoice": day(card.runs[0]["uploaded_at"]) if count else "None yet"}))
        else:
            st.html(components.empty_state("building", "No record", "Invoices from this supplier always go to a person."))

    with st.container(key="supplier_lists", border=True):
        invoices, items, orders = st.tabs([f"Invoices ({count})", "Prices against orders", f"Purchase orders ({len(card.orders)})"])
        with invoices:
            if count:
                st.dataframe([{
                    "Invoice": insight.field(r, "invoice_number") or r["filename"], "Invoice date": insight.field(r, "invoice_date"),
                    "Received": r["uploaded_at"][:10], "Amount": insight.amount(r), "Currency": insight.field(r, "currency"),
                    "Status": [insight.LABELS[r["status"]]], "Problems": insight.exceptions(r)} for r in card.runs],
                    hide_index=True, placeholder="–", alt=f"Invoices from {card.name}",
                    column_config={"Amount": tables.AMOUNT, "Status": tables.STATUS, "Problems": tables.TAGS})
            else:
                st.html(components.empty_state("inbox", "No invoices yet", "Invoices from this supplier will be listed here."))
        with items:
            if rows := scorecard.by_item(card):
                st.dataframe([{
                    "Item": r["item"], "PO": r["order"], "Order price": r["agreed"], "Latest billed": r["latest"], "Highest billed": r["highest"],
                    "Highest difference": scorecard.gap_text(r["gap"]), "Invoices": r["invoices"]} for r in rows],
                    hide_index=True, alt=f"Prices billed by {card.name} against its orders",
                    column_config={name: tables.AMOUNT for name in ("Order price", "Latest billed", "Highest billed")})
            else:
                st.html(components.empty_state("inbox", "Nothing to compare", "Prices appear once an invoice is matched to one of its orders."))
        with orders:
            if card.orders:
                st.dataframe([{
                    "PO": o.po_number, "PO date": o.po_date, "Valid until": o.valid_until, "PO amount": o.total,
                    "Invoiced": uses[o.po_number]["billed"], "Remaining": uses[o.po_number]["remaining"], "Currency": o.currency,
                    "Status": [word(o.status)]} for o in card.orders], hide_index=True, alt=f"Purchase orders issued to {card.name}",
                    column_config={**{name: tables.AMOUNT for name in ("PO amount", "Invoiced", "Remaining")}, "Status": tables.PO_STATUS})
            else:
                st.html(components.empty_state("inbox", "No purchase orders", "Nothing has been ordered from this supplier."))


def listing(cards: list[scorecard.Card]) -> None:
    action = shell.header("Records", "Suppliers", "How each supplier's invoices have gone: approvals, prices and common problems.")
    if not cards:
        st.html('<div class="panel">' + components.empty_state(
            "inbox", "No suppliers yet", "Suppliers appear once they have a purchase order or an invoice.") + "</div>")
        return
    belongs = supplier_register.CATEGORIES
    counts = {name: sum(map(test, cards)) for name, test in belongs.items()}
    # The totals are the category tabs too, so each figure appears once
    category = st.segmented_control("Category", list(belongs), default="All", required=True, key="supplier_category",
                                    label_visibility="collapsed", persist_state="session", width="stretch",
                                    format_func=lambda c: supplier_register.label(c, counts[c]))
    with st.container(key="suppliers_table", border=True, gap="small"):
        one, two = st.columns([5, 2])
        words = one.text_input("Search by supplier", placeholder="Supplier", icon=":material/search:", key="suppliers_search",
                               persist_state="session", label_visibility="collapsed").strip().lower()
        order = two.selectbox("Sort by", list(supplier_register.SORTS), key="suppliers_sort", persist_state="session",
                              label_visibility="collapsed", format_func=lambda name: f"Sort: {name}")
        shown = [c for c in cards if belongs[category](c) and words in " ".join([c.name, *c.printed]).lower()]
        if not shown:
            st.html(components.empty_state("inbox", "No suppliers match", "Try another name or category."))
            return
        shown.sort(key=supplier_register.SORTS[order])
        label, file = supplier_register.export(shown)
        action.download_button(label, file, "suppliers.csv", "text/csv", icon=":material/download:",
                               help="The ticked suppliers, or everything listed, as CSV.")
        supplier_register.show(shown)


supplier_register.go_on()
try:
    all_vendors, all_orders = data.orders()
except (OSError, ValueError) as problem:
    all_vendors, all_orders = [], []
    st.error(f"The purchase orders cannot be read: {plain(problem)}")
runs = data.history()
found = scorecard.cards(all_vendors, all_orders, runs)
opened = next((c for c in found if c.key == st.session_state.get("supplier")), None)
if opened:
    detail(opened, runs)
else:
    listing(found)
