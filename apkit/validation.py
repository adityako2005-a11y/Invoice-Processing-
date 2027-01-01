"""Deterministic checks on extracted data: completeness, dates and arithmetic."""

from datetime import date
from decimal import Decimal
from typing import List

from .models import Check, Invoice
from .policy import MANDATORY_FIELDS, ROUNDING_TOLERANCE


def _d(value) -> Decimal:
    return Decimal(str(value or 0))


def _close(a: Decimal, b: Decimal) -> bool:
    return abs(a - b) <= ROUNDING_TOLERANCE


def validate(invoice: Invoice, today: date | None = None) -> List[Check]:
    today = today or date.today()
    checks: List[Check] = []

    def add(name, status, detail):
        checks.append(Check(name=name, status=status, detail=detail))

    missing = [f for f in MANDATORY_FIELDS if getattr(invoice, f) in (None, "", [])]
    add("mandatory_fields", "failed" if missing else "passed",
        "Missing: " + ", ".join(f.replace("_", " ") for f in missing) if missing else "All mandatory fields are present.")

    add("legibility", "failed" if invoice.unreadable_fields else "passed",
        "Unreadable, needs verification: " + ", ".join(invoice.unreadable_fields)
        if invoice.unreadable_fields else "No unreadable fields reported.")

    if invoice.embedded_instructions:
        quoted = "; ".join(f"'{text[:120]}'" for text in invoice.embedded_instructions[:3])
        add("document_instructions", "failed", f"The document contains text aimed at an automated system: {quoted}. "
                                               "It was not followed. Confirm the invoice with the supplier.")

    if invoice.invoice_count > 1:
        add("single_invoice", "failed", f"The file contains {invoice.invoice_count} invoices that could not be separated. "
                                         "Upload them separately.")

    if invoice.invoice_date:
        try:
            issued = date.fromisoformat(invoice.invoice_date)
            add("invoice_date", "failed" if issued > today else "passed",
                f"Invoice date {issued} is in the future." if issued > today else f"Invoice date {issued} is valid.")
        except ValueError:
            add("invoice_date", "failed", f"Cannot interpret date '{invoice.invoice_date}'.")

    # Line arithmetic: quantity x unit price = line total
    wrong, unchecked = [], 0
    for number, item in enumerate(invoice.line_items, 1):
        if None in (item.quantity, item.unit_price, item.line_total):
            unchecked += 1
        elif not _close(_d(item.quantity) * _d(item.unit_price), _d(item.line_total)):
            wrong.append(f"line {number}: {item.quantity:g} x {item.unit_price:,.2f} is not {item.line_total:,.2f}")
    if wrong:
        add("line_arithmetic", "failed", "; ".join(wrong))
    elif unchecked or not invoice.line_items:
        add("line_arithmetic", "not_checked", f"{unchecked} line(s) lack a quantity, price or total.")
    else:
        add("line_arithmetic", "passed", "Every line total is correct.")

    totals = [item.line_total for item in invoice.line_items]
    lines_sum = sum((_d(t) for t in totals), Decimal(0)) if totals and None not in totals else None
    included = bool(invoice.prices_include_tax)
    tax_amounts = [t.amount for t in invoice.tax_lines]
    stated_tax = sum((_d(a) for a in tax_amounts), Decimal(0))  # an included tax may be named without an amount
    if invoice.subtotal is None or lines_sum is None:
        add("subtotal", "not_checked", "Subtotal or line totals are not available.")
    else:
        ok = _close(lines_sum, _d(invoice.subtotal))
        # Lines can include tax while the subtotal shows the value before tax.
        ok = ok or (included and _close(lines_sum, _d(invoice.subtotal) + stated_tax))
        add("subtotal", "passed" if ok else "failed",
            f"Lines sum to {lines_sum:,.2f}; stated subtotal is {invoice.subtotal:,.2f}"
            + (" (line prices include tax)." if included else "."))

    base = invoice.subtotal if invoice.subtotal is not None else lines_sum
    if included and lines_sum is not None:
        base = lines_sum  # already includes the tax, so it is not added again
    if invoice.total_amount is None or base is None or (None in tax_amounts and not included):
        add("total", "not_checked", "Total, subtotal or a tax amount is not available.")
    else:
        tax = Decimal(0) if included else stated_tax
        computed = _d(base) - abs(_d(invoice.discount)) + _d(invoice.freight) + _d(invoice.other_charges) + tax
        ok = _close(computed, _d(invoice.total_amount))
        add("total", "passed" if ok else "failed",
            f"Components give {computed:,.2f}; stated total is {invoice.total_amount:,.2f}"
            + (" (tax is included in the prices)." if included else "."))

    # Stated tax amount against stated rate. A warning, because tax bases vary.
    if base is not None and not invoice.prices_include_tax:
        rated = [t for t in invoice.tax_lines if t.rate_percent is not None and t.amount is not None]
        if rated and len(rated) == len(invoice.tax_lines):
            taxable = _d(base) - abs(_d(invoice.discount))
            expected = sum((taxable * _d(t.rate_percent) / 100 for t in rated), Decimal(0))
            stated = sum((_d(t.amount) for t in rated), Decimal(0))
            charged = expected + sum(((_d(invoice.freight) + _d(invoice.other_charges)) * _d(t.rate_percent) / 100
                                      for t in rated), Decimal(0))
            if _close(charged, stated):  # freight can be taxed too
                expected = charged
            add("tax", "passed" if _close(expected, stated) else "warning",
                f"Stated rates give {expected:,.2f} tax; invoice shows {stated:,.2f}.")

    return checks
