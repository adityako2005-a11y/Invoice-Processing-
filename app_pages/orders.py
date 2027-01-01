"""Purchase Orders: authorised spend and how much of it is used."""


import streamlit as st

from apkit import posheet, refdata, settings, storage
from apkit.rules import gst_status
from interface import components, data, insight, jobs, order_register, shell, tables
from interface.order_register import word
from interface.text import day, money, plain

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def back() -> None:
    st.session_state.pop("order", None)


def spreadsheet(vendors, orders) -> None:
    """Replace, download or restore the purchase orders."""
    uploaded = refdata.upload_stamp() is not None
    st.markdown(f"**In use:** {'your uploaded spreadsheet' if uploaded else 'the sample spreadsheet'}")
    file = st.file_uploader("Upload purchase orders (Excel or CSV)", type=["xlsx", "csv"])
    st.caption("One row per item, on the first sheet. The file replaces all purchase orders. Required columns: "
               + ", ".join(posheet.REQUIRED) + ". New suppliers also need vendor_status.")
    if st.button("Use this file", type="primary", disabled=not file):
        try:
            refdata.use_file(file.getvalue())
        except (OSError, ValueError) as error:
            st.error(f"Nothing was changed. {plain(error)}")
        else:
            changed("Purchase orders replaced")
    if orders:
        st.download_button("Download current orders (Excel)", posheet.export(vendors, orders), "purchase_orders.xlsx", XLSX,
                           icon=":material/download:")
    if uploaded and st.button("Go back to the sample purchase orders"):
        refdata.use_samples()
        changed("Using the sample purchase orders")
    st.caption("Earlier approvals still count against a PO with the same number, so reset the history under Settings "
               "if you switch to unrelated data.")


def changed(message: str) -> None:
    for key in ("result", "order"):
        st.session_state.pop(key, None)
    jobs.notify(message)
    st.rerun()


def detail(order, vendor, use: dict) -> None:
    action = shell.header("Records", "Purchase Orders", f"{vendor.name if vendor else 'Unknown supplier'}. "
                          f"{word(order.status)}.", trail=order.po_number)
    action.button("Back to purchase orders", icon=":material/arrow_back:", on_click=back)
    figures = components.strip(4)
    components.tile(figures[0], "Authorised amount", money(order.total, order.currency, False), help="Including tax.")
    components.tile(figures[1], "Invoiced to date", money(use["billed"], order.currency, False),
                      help="The opening figure in the spreadsheet plus invoices approved here.")
    components.tile(figures[2], "Remaining balance", money(use["remaining"], order.currency, False))
    components.tile(figures[3], "Utilisation", f"{use['share']:.0%}")

    left, right = st.columns([5, 4], gap="medium")
    with left, st.card("Line items", height="stretch"):
        st.dataframe([{
            "Code": line.product_code, "Item": line.description, "Quantity": line.quantity, "Unit": line.unit,
            "Unit price": line.unit_price, "Value": line.quantity * line.unit_price,
            **({"Received": line.received_quantity} if any(l.received_quantity is not None for l in order.lines) else {}),
            **({"Pack": f"{line.pack_unit} of {line.pack_size:g}" if line.pack_size else None} if any(l.pack_size for l in order.lines) else {}),
        } for line in order.lines], hide_index=True, column_config={"Unit price": tables.AMOUNT, "Value": tables.AMOUNT},
            alt=f"Line items on {order.po_number}")
        st.html(components.facts({
            "Before tax": money(order.subtotal, order.currency), **({"Agreed freight": money(order.freight_amount, order.currency)} if order.freight_amount else {}),
            "Tax": f"{order.tax_percent:g}%",
            "Total authorised": money(order.total, order.currency)}))
    with right, st.card("Order and supplier", height="stretch"):
        st.html(components.facts({
            "Supplier": vendor.name if vendor else None, "Supplier status": word(vendor.status) if vendor else None,
            "Tax ID": vendor.tax_id if vendor else None,
            "GST status": (word(gst_status(vendor)) if gst_status(vendor) else "Not recorded") if vendor else None, "PO date": day(order.po_date), "Valid until": day(order.valid_until),
            "Tolerance": f"{settings.load(storage.DEFAULT_DB).tolerance_percent:g}%"}))

    with st.card("Invoicing history", caption="Only approved invoices reduce the balance. This app holds no payment records."):
        st.html(components.facts({
            "Invoiced before this app": money(use["opening"], order.currency),
            "Approved here": money(use["approved"], order.currency),
            "Awaiting review, not counted": money(use["held"], order.currency)}))
        running, rows = use["opening"], []
        for run in reversed(use["runs"]):  # oldest first
            amount = insight.amount_on(run, order.po_number)
            if run["status"] == "approved":
                running += amount or 0
            rows.append({"Invoice": insight.field(run, "invoice_number"), "Invoice date": insight.field(run, "invoice_date"),
                         "Processed": run["uploaded_at"][:10], "Amount": amount,
                         "Status": [insight.LABELS[run["status"]]], "Invoiced to date": running})
        if rows:
            st.dataframe(rows, hide_index=True, placeholder="–", alt=f"Invoices matched to {order.po_number}",
                         column_config={"Amount": tables.AMOUNT, "Invoiced to date": tables.AMOUNT, "Status": tables.STATUS})
        else:
            st.html(components.empty_state("inbox", "No invoices yet", "Invoices matched to this PO will be listed here."))


def listing(vendors, orders, uses: dict) -> None:
    order_register.go_to_invoices()
    value = order_register.authorised(orders)
    action = shell.header("Records", "Purchase Orders", "Authorised purchases and how much of each is invoiced."
                          + (f" {value} in all, cancelled orders left out." if value else ""))
    with action.popover("Manage spreadsheet", icon=":material/table_view:", type="primary", width="content"):
        spreadsheet(vendors, orders)
    if not orders:
        return
    names = {v.vendor_id: v.name for v in vendors}
    belongs = order_register.CATEGORIES
    counts = order_register.counts(orders, uses)
    # The totals are the category tabs too, so each figure appears once
    category = st.segmented_control("Category", list(belongs), default="All", required=True, key="order_category",
                                    label_visibility="collapsed", persist_state="session", width="stretch",
                                    format_func=lambda c: order_register.card(c, counts[c]))
    chosen = [o for o in orders if belongs[category](o, uses[o.po_number])]

    with st.container(key="orders_table", border=True, gap="small"):
        one, two, three = st.columns([4, 3, 2])
        words = one.text_input("Search by PO number or supplier", placeholder="PO number or supplier", icon=":material/search:",
                               key="orders_search", persist_state="session", label_visibility="collapsed").strip().lower()
        suppliers = two.multiselect("Vendor", sorted({names.get(o.vendor_id) or "Unknown supplier" for o in orders}), key="orders_vendor",
                                    persist_state="session", label_visibility="collapsed", placeholder="All vendors")
        order = three.selectbox("Sort by", list(order_register.SORTS), key="orders_sort", persist_state="session",
                                label_visibility="collapsed", format_func=lambda name: f"Sort: {name}")
        shown = [o for o in chosen if words in f"{o.po_number} {names.get(o.vendor_id)}".lower()
                 and (not suppliers or (names.get(o.vendor_id) or "Unknown supplier") in suppliers)]
        if not shown:
            st.html(components.empty_state("inbox", "No purchase orders match", "Try another number, supplier or category."))
            return
        key, largest_first = order_register.SORTS[order]
        shown.sort(key=lambda o: key(o, uses[o.po_number]), reverse=largest_first)
        label, file = order_register.export(shown, names, uses)
        action.download_button(label, file, "purchase_orders.csv", "text/csv", icon=":material/download:",
                               help="The ticked orders, or everything listed, as CSV.")
        order_register.show(shown, names, uses)

try:
    all_vendors, all_orders = data.orders()
except (OSError, ValueError) as problem:
    all_vendors, all_orders = [], []
    st.error(f"The purchase orders cannot be read: {plain(problem)}")
runs = data.history()
used = {o.po_number: insight.usage(o, runs) for o in all_orders}
selected = next((o for o in all_orders if o.po_number == st.session_state.get("order")), None)
if selected:
    detail(selected, next((v for v in all_vendors if v.vendor_id == selected.vendor_id), None), used[selected.po_number])
else:
    listing(all_vendors, all_orders, used)
