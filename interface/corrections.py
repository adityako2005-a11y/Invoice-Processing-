"""The Correct a value form: pick what was read wrongly from one list, then type what the invoice says."""

from datetime import date

import streamlit as st

from apkit.matching import identify_vendor, po_references
from apkit.models import Invoice
from apkit.review import LINE_FIELDS, TAX_FIELDS

from . import insight
from .text import plain

_HEADER = {"vendor_name": "Supplier name", "vendor_tax_id": "Supplier tax ID", "invoice_number": "Invoice number",
           "invoice_date": "Invoice date", "due_date": "Due date", "currency": "Currency"}
_AMOUNTS = {"subtotal": "Subtotal", "discount": "Discount", "freight": "Freight", "other_charges": "Other charges",
            "total_amount": "Invoice total"}
_PARTS = {"description": "Description", "product_code": "Product code", "quantity": "Quantity", "unit": "Unit",
          "unit_price": "Unit price", "line_total": "Line total", "name": "Tax name", "rate_percent": "Rate (%)", "amount": "Tax amount"}
_NUMBERS = {*_AMOUNTS, "quantity", "unit_price", "line_total", "rate_percent", "amount"}
# A failed check that usually means one value was misread
_SUSPECTS = {"invoice_date": "invoice_date", "total": "total_amount", "subtotal": "subtotal"}


def options(invoice: dict) -> dict[str, str]:
    """Everything that can be corrected on this invoice, with what to call it. A line or a tax is one entry."""
    listed = dict(_HEADER)
    if not invoice["vendor_tax_id"] and "vendor_tax_id" not in invoice["unreadable_fields"]:
        del listed["vendor_tax_id"]  # it is not printed, so only the supplier can add it
    listed |= {f"bank_account_{n}": "Bank account" + (f" {n}" if n > 1 else "") for n in range(1, len(invoice.get("bank_accounts") or []) + 1)}
    lines = invoice["line_items"]
    if invoice["document_type"] == "credit_note":  # its lines follow the credited invoice, so it has no PO of its own
        listed["credited_invoice_number"] = "Credited invoice number"
    else:
        if len(po_references(Invoice(**invoice))) < 2:
            listed["po_number"] = "Purchase order"
        if len(lines) > 1 or "po_number" not in listed:
            listed["line_pos"] = "Purchase order for each line"
        listed["exchange_rate"] = "Exchange rate"
    listed |= _AMOUNTS
    listed |= {f"line_{n}": f"Line {n}: {item['description'] or item['product_code'] or 'no description'}" for n, item in enumerate(lines, 1)}
    return listed | {f"tax_{n}": f"Tax: {line['name'] or n}" for n, line in enumerate(invoice["tax_lines"], 1)}


def suggested(run: dict, listed: dict[str, str], foreign: bool) -> list[str]:
    """What the checks point at, so the usual correction is one step away."""
    invoice, kinds = run["invoice"], insight.exceptions(run)
    names = {n for n in ("vendor_name", "invoice_number", "invoice_date", "currency", "total_amount") if invoice[n] in (None, "")}
    names |= set(invoice["unreadable_fields"]) | {"credited_invoice_number"}
    names |= {_SUSPECTS[c["name"]] for c in run["checks"] if c["status"] == "failed" and c["name"] in _SUSPECTS}
    if "PO mismatch" in kinds:
        names.add("po_number")
    if "po_number" not in listed:
        names.add("line_pos")
    if foreign:
        names.add("exchange_rate")
    return [name for name in listed if name in names]


def _input(slot, name: str, part: str, label: str, was, key: str):
    """One box, starting from what was read."""
    key = f"{name}_{key}"
    if part in ("invoice_date", "due_date"):
        try:
            start = date.fromisoformat(was or "")
        except ValueError:
            start = None
        picked = slot.date_input(label, start, key=key, format="YYYY-MM-DD")
        return picked.isoformat() if picked else None
    if part in _NUMBERS:
        return slot.number_input(label, value=None if was is None else float(was), key=key, format="%.2f")
    typed = slot.text_input(label, was or "", key=key).strip()
    return typed.upper() if part == "currency" else typed


def _line_orders(run: dict, orders: list[str], key: str, blank: str) -> list[str | None]:
    """A PO for each line, starting from what the app worked out."""
    items = run["invoice"]["line_items"]
    current = [item.get("po_number") for item in items]
    for part in run.get("allocations") or []:
        for index in part["lines"]:
            current[index] = part["po_number"]
    slots = st.columns(2)
    return [slots[i % 2].selectbox(f"PO for line {i + 1}: {plain(item['description'] or item['product_code'] or 'no description')}",
                                   orders, key=f"line_po_{i}_{key}", placeholder=blank,
                                   index=orders.index(current[i]) if current[i] in orders else None)
            for i, item in enumerate(items)]


def form(run: dict, vendors: list, orders: list, foreign: bool, key: str) -> tuple[dict, list[str]]:
    """What was changed, for `review`, and the names of values that were left empty."""
    invoice = run["invoice"]
    listed = options(invoice)
    chosen = st.multiselect("Values to correct", list(listed), default=suggested(run, listed, foreign), format_func=listed.get,
                            key=f"fix_{key}", placeholder="Choose from everything that was read",
                            help="Every value read from the invoice is listed. Type to search.")
    chosen = [name for name in listed if name in chosen]  # in the order an invoice is read
    changed, emptied = {}, []

    def ask(slot, name: str, part: str, label: str, was) -> None:
        now = _input(slot, name, part, label, was, key)
        if now in (None, "") and was not in (None, ""):
            emptied.append(label)
        elif now not in (None, "") and now != was:
            changed[name] = now

    single = [name for name in chosen if name != "line_pos" and not name.startswith(("line_", "tax_"))]
    slots = [slot for _ in range(0, len(single), 2) for slot in st.columns(2)]
    supplied = None
    for slot, name in zip(slots, single):
        label = plain(listed[name])
        if name == "po_number":
            supplied = _supplied(run, changed, vendors, orders)
            order = slot.selectbox(label, supplied, key=f"po_{key}", placeholder="Choose a PO",
                                   index=supplied.index(run["matched_po"]) if run["matched_po"] in supplied else None)
            if order and order != run["matched_po"]:
                changed[name] = order
        elif name == "exchange_rate":
            rate = slot.number_input(f"Exchange rate: PO currency for 1 {plain(invoice['currency'] or 'unit')}", value=None, min_value=0.0,
                                     format="%.4f", key=f"rate_{key}", placeholder="Only if the PO is in another currency")
            if rate is not None:
                changed[name] = rate
        elif name == "credited_invoice_number":
            ask(slot, name, name, label, ", ".join(invoice.get("credited_invoice_numbers") or []))
        elif name.startswith("bank_account_"):
            ask(slot, name, name, label, invoice["bank_accounts"][int(name.rsplit("_", 1)[1]) - 1])
        else:
            ask(slot, name, name, label, invoice[name])
    if "line_pos" in chosen:
        picked = _line_orders(run, _supplied(run, changed, vendors, orders), key,
                              "Same as the purchase order above" if "po_number" in chosen else "Choose a PO")
        if any(picked):
            changed["line_pos"] = picked
    for kind, stored, parts in (("line_", "line_items", LINE_FIELDS), ("tax_", "tax_lines", TAX_FIELDS)):
        for name in (n for n in chosen if n.startswith(kind) and n != "line_pos"):
            item = invoice[stored][int(name.removeprefix(kind)) - 1]
            st.markdown(f"**{plain(listed[name])}**")
            slots = [slot for _ in range(0, len(parts), 3) for slot in st.columns(3)]
            for slot, part in zip(slots, parts):
                ask(slot, f"{name}_{part}", part, _PARTS[part], item.get(part))
    return changed, emptied


def _supplied(run: dict, changed: dict, vendors: list, orders: list) -> list[str]:
    """The supplier's POs, or all of them while the supplier is not known. A corrected supplier counts at once."""
    known = {f: changed[f] for f in ("vendor_name", "vendor_tax_id") if f in changed}
    vendor, _ = identify_vendor(Invoice(**{**run["invoice"], **known}), vendors)
    return [p.po_number for p in orders if not vendor or p.vendor_id == vendor.vendor_id]
