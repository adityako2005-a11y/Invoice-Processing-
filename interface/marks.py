"""Which printed values to mark on the invoice, from the checks that did not pass. No Streamlit here."""

import re
from datetime import date
from typing import NamedTuple

from apkit.matching import find_line, po_references
from apkit.models import Invoice, LineItem, PurchaseOrder

from .insight import check_name
from .text import number


class Target(NamedTuple):
    label: str
    reason: str
    status: str  # failed or warning
    texts: tuple[str, ...]  # ways the value may be printed
    row: tuple[str, ...] = ()  # text on the same invoice line, when the value belongs to one
    last: bool = False  # a total can repeat a figure above it, so the last one is meant
    item: str = ""  # the line number or product code, when it is about one line


_FIELDS = {
    "vendor_identity": "vendor_name", "vendor_status": "vendor_name", "vendor_tax_id": "vendor_tax_id", "duplicate": "invoice_number",
    "invoice_date": "invoice_date", "po_validity": "invoice_date", "total": "total_amount", "amount": "total_amount",
    "approval_limit": "total_amount", "credit_amount": "total_amount", "subtotal": "subtotal", "currency": "currency",
}
_LABELS = {"vendor_name": "Supplier", "vendor_tax_id": "Supplier tax ID", "invoice_number": "Invoice number", "invoice_date": "Invoice date",
           "total_amount": "Invoice total", "subtotal": "Subtotal", "currency": "Currency"}


def figures(value: float | None) -> tuple[str, ...]:
    if value is None:
        return ()
    value, forms = abs(value), []
    for text in (number(value), number(value, "INR"), f"{value:.2f}"):
        forms += [text, text[:-3]] if text.endswith(".00") else [text]
    return tuple(dict.fromkeys(forms))


def dates(iso: str | None) -> tuple[str, ...]:
    try:
        day = date.fromisoformat(iso or "")
    except ValueError:
        return (iso,) if iso else ()
    d, m, y = day.day, day.month, day.year
    forms = [iso]
    for text in (f"{d:02}", str(d)):
        forms += [f"{text}{sep}{m:02}{sep}{y}" for sep in "/-."]
        forms += [f"{text}{sep}{day:{month}}{sep}{y}" for sep in " -" for month in ("%B", "%b")]
        forms += [f"{day:{month}} {text}, {y}" for month in ("%B", "%b")]
    return tuple(dict.fromkeys(forms))


def _lines(check: dict, result: dict, invoice: Invoice) -> list[Target]:
    """A check on the items names the lines, or the PO's product codes, that it stopped."""
    from .components import separate  # components also draws the marks' key
    orders = [PurchaseOrder(**o) for o in [part["purchase_order"] for part in result.get("allocations") or []] or [result.get("purchase_order")] if o]

    def target(item: LineItem, label: str, texts: tuple[str, ...], which: str) -> Target:
        words = " ".join((item.description or "").split()[:3])
        anchor = tuple(t for t in (item.product_code, words) if t)
        return Target(label, check_name(check["name"]), check["status"], texts or anchor, anchor, item=which)

    found = []
    for text in separate(check["detail"]):
        text = re.sub(r"^[^\s:]+: (?=line )", "", text, flags=re.I)  # the PO, when there are several
        if at := re.match(r"line (\d+)", text, re.I):
            index = int(at[1]) - 1
            if index >= len(invoice.line_items):
                continue
            item = invoice.line_items[index]
            if check["name"] == "line_arithmetic":
                found.append(target(item, "Line total", figures(item.line_total), at[1]))
            elif "unit price" in text and "no quantity" not in text or " credits " in text:
                found.append(target(item, "Unit price", figures(item.unit_price), at[1]))
            else:
                found.append(target(item, "Item", (), at[1]))
        elif at := re.match(r"(.+): [\d.,]+ billed to date", text):
            for item in invoice.line_items:
                if item.product_code == at[1] or any((line := find_line(item, o)) and line.product_code == at[1] for o in orders):
                    found.append(target(item, "Quantity", () if item.quantity is None else (f"{item.quantity:g}", *figures(item.quantity)), at[1]))
        elif "bundles its items" in text:
            found += [target(item, "Item", (), str(n)) for n, item in enumerate(invoice.line_items, 1)]
    return found


def targets(result: dict) -> tuple[Target, ...]:
    """What the system found, even if a reviewer decided it later."""
    if not result["invoice"]:
        return ()
    invoice, found = Invoice(**result["invoice"]), []
    checks = result["review"]["system_decision"]["checks"] if result.get("review") else result["checks"]
    for check in checks:
        name, status = check["name"], check["status"]
        if status not in ("failed", "warning"):
            continue

        def add(label: str, texts, last: bool = False) -> None:
            if texts := tuple(t for t in texts if t):
                found.append(Target(label, check_name(name), status, texts, last=last))

        if name in _FIELDS:
            field = _FIELDS[name]
            value = getattr(invoice, field)
            texts = dates(value) if field == "invoice_date" else figures(value) if field in ("total_amount", "subtotal") else (value,)
            add(_LABELS[field], texts, last=field == "total_amount" or field == "subtotal" and value != invoice.total_amount)
        elif name in ("line_match", "goods_receipt", "credit_lines", "line_arithmetic"):
            found += _lines(check, result, invoice)
        elif name in ("tax", "po_tax"):
            for line in invoice.tax_lines:
                add("Tax", figures(line.amount))
        elif name == "extra_charges":
            for amount in (invoice.freight, invoice.other_charges):
                if amount:
                    add("Extra charge", figures(amount))
        elif name in ("po_match", "po_status", "po_reference"):
            for reference in po_references(invoice):
                add("PO number", (reference,))
        elif name == "bank_details":
            for account in invoice.bank_accounts:
                add("Bank account", (account,))
        elif name == "credit_match":
            for reference in invoice.credited_invoice_numbers:
                add("Credited invoice", (reference,))
        elif name == "document_instructions":
            for text in invoice.embedded_instructions:
                add("Text aimed at an AI", (text, " ".join(text.split()[:6])))
    return tuple(dict.fromkeys(found))
