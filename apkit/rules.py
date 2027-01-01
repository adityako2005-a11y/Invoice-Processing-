"""Company rules: duplicates, vendor and PO status, and invoice-to-PO comparison."""

import re
from datetime import date
from decimal import Decimal
from typing import List, Optional

from .matching import (d, find_line, in_po_units, line_value, net_price, normalise_name, normalise_ref, normalise_unit,
                       unit_factor)
from .models import Check, Invoice, PurchaseOrder, Vendor
from .policy import ROUNDING_TOLERANCE, Status
from .settings import Rules

LOOKALIKES = str.maketrans("OILSBZ", "011582")

def _check(name, ok, detail, rejects=False) -> Check:
    return Check(name=name, status="passed" if ok else "failed", detail=detail, rejects=rejects and not ok)


def _sentence(problems: List[str]) -> str:
    text = "; ".join(problems)
    return text[0].upper() + text[1:] + "."


def vendor_key(vendor: Optional[Vendor], invoice: Invoice) -> str:
    return vendor.vendor_id if vendor else normalise_name(invoice.vendor_name)


def allocated(run: dict) -> List[tuple]:
    """(PO number, amount with tax, [(product code, quantity)]) for each PO a run was matched to.

    Amounts are in the PO's currency. Those of a credit note are negative, because it gives money back to the PO.
    """
    if run.get("allocations"):
        return [(a["po_number"], a["amount"], a["billed_lines"]) for a in run["allocations"]]
    if not run.get("matched_po"):
        return []
    amount = run.get("billed_amount")  # differs from the printed total on a credit note or a converted invoice
    return [(run["matched_po"], run["invoice"]["total_amount"] if amount is None else amount, run.get("billed_lines", []))]


def convert(invoice: Invoice, rate: float, currency: str) -> Invoice:
    """The invoice in another currency."""
    def at_rate(value):
        return None if value is None else float(d(value) * d(rate))

    return invoice.model_copy(update={
        "currency": currency,
        **{f: at_rate(getattr(invoice, f)) for f in ("subtotal", "discount", "freight", "other_charges", "total_amount")},
        "line_items": [i.model_copy(update={f: at_rate(getattr(i, f)) for f in ("unit_price", "line_total")})
                       for i in invoice.line_items],
        "tax_lines": [t.model_copy(update={"amount": at_rate(t.amount)}) for t in invoice.tax_lines]})


def freight_left(order: PurchaseOrder, history: List[dict]) -> Decimal:
    """Agreed freight that no approved invoice has used yet."""
    used = Decimal(0)
    for run in history:
        if run["status"] == Status.APPROVED:
            for part in run.get("allocations") or []:
                if part["po_number"] == order.po_number:
                    used += d(part.get("freight"))
            if run.get("matched_po") == order.po_number:
                sign = -1 if run["invoice"]["document_type"] == "credit_note" else 1
                used += sign * abs(d(run["invoice"].get("freight"))) * d(run.get("exchange_rate") or 1)
    return max(d(order.freight_amount) - used, Decimal(0))


def split_freight(invoice: Invoice, orders: List[PurchaseOrder], history: List[dict]) -> List[Decimal]:
    """Each PO takes freight up to what it agreed to. Any excess belongs to none of them."""
    rest, shares = d(invoice.freight), []
    for order in orders:
        shares.append(max(min(rest, freight_left(order, history)), Decimal(0)))
        rest -= shares[-1]
    return shares


def split_total(invoice: Invoice, parts: List[tuple[PurchaseOrder, List[int]]],
                freight: Optional[List[Decimal]] = None) -> List[Optional[float]]:
    """Each PO's share of the invoice total, by the value of its lines and freight with that PO's tax. The shares add
    up exactly."""
    if invoice.total_amount is None:
        return [None] * len(parts)
    weights = [(sum(line_value(invoice.line_items[i]) for i in lines) + extra)
               * (1 if invoice.prices_include_tax else 1 + d(order.tax_percent) / 100)
               for (order, lines), extra in zip(parts, freight or [Decimal(0)] * len(parts))]
    total = d(invoice.total_amount)
    shares = [(total * weight / sum(weights)).quantize(Decimal("0.01")) for weight in weights]
    shares[-1] = total - sum(shares[:-1])
    return [float(share) for share in shares]


def billed_amounts(orders: List[PurchaseOrder], history: List[dict]) -> dict[str, Decimal]:
    """Money already invoiced per PO: the opening figure plus every approved run."""
    billed = {p.po_number: d(p.previously_invoiced_amount) for p in orders}
    for run in history:
        if run["status"] == Status.APPROVED:
            for number, amount, _ in allocated(run):
                if number in billed:
                    billed[number] += d(amount)
    return billed


def similar_number(a: Optional[str], b: Optional[str]) -> bool:
    """INV-501 is similar to INV-5O1, INV-0501, 501 and INV-501A, but not to INV-502."""
    one, two = normalise_ref(a), normalise_ref(b)
    if not one or not two:
        return False
    if one.translate(LOOKALIKES) == two.translate(LOOKALIKES):
        return True
    digits = [[int(run) for run in re.findall(r"\d+", text)] for text in (a, b)]
    letters = [re.sub(r"\d", "", text) for text in (one, two)]
    return bool(digits[0]) and digits[0] == digits[1] and (letters[0] in letters[1] or letters[1] in letters[0])


def duplicate_check(invoice: Invoice, key: str, file_hash: str, history: List[dict]) -> Check:
    """Compares with other runs of the same kind.

    A rejected one counts only if nothing has changed: suppliers are expected to correct an invoice and send it again.
    """
    number = normalise_ref(invoice.invoice_number)
    priors = [r for r in history if r["status"] in (Status.APPROVED, Status.PENDING_REVIEW) and r.get("invoice")
              and r["invoice"]["document_type"] == invoice.document_type]
    priors.sort(key=lambda r: r["status"] != Status.APPROVED)  # approved ones first

    for run in priors:
        old = run["invoice"]
        same_number = number and run.get("vendor_key") == key and normalise_ref(old["invoice_number"]) == number
        if run["file_hash"] != file_hash and not same_number:
            continue
        same_total = old["total_amount"] == invoice.total_amount
        if run["status"] == Status.APPROVED and same_total:
            return _check("duplicate", False, f"Duplicate of invoice {old['invoice_number']}, already approved in "
                                              f"{run['run_id']}.", rejects=True)
        if same_total:
            return _check("duplicate", False, f"The same invoice is already awaiting review in {run['run_id']}.")
        if run["file_hash"] == file_hash:
            return _check("duplicate", False, f"The same file was already processed in {run['run_id']}, but its total was read "
                                              "differently. Confirm which one is right.")
        return _check("duplicate", False, f"Invoice number {invoice.invoice_number} was seen in {run['run_id']} "
                                          "with a different total. Confirm which version is valid.")

    for run in priors:
        old = run["invoice"]
        if (run.get("vendor_key") == key and invoice.total_amount is not None
                and old["total_amount"] == invoice.total_amount and old["invoice_date"] == invoice.invoice_date):
            return _check("duplicate", False, f"Possible duplicate: same supplier, date and total as "
                                              f"{run['run_id']}, but a different invoice number.")
        if (run.get("vendor_key") == key and invoice.total_amount is not None
                and old["total_amount"] == invoice.total_amount
                and similar_number(invoice.invoice_number, old["invoice_number"])):
            return _check("duplicate", False, f"Possible duplicate: same supplier and total as {run['run_id']}, and invoice "
                                              f"number {invoice.invoice_number} is almost the same as "
                                              f"{old['invoice_number']}.")

    for run in history:
        if run["status"] != Status.REJECTED or not run.get("invoice") or run["invoice"]["document_type"] != invoice.document_type:
            continue
        same_number = number and run.get("vendor_key") == key and normalise_ref(run["invoice"]["invoice_number"]) == number
        if run["file_hash"] == file_hash or (same_number and run["invoice"]["total_amount"] == invoice.total_amount):
            return _check("duplicate", False, f"The same invoice was already rejected in {run['run_id']}. Check that the reason "
                                              "for rejecting it no longer applies.")
        if same_number:
            return Check(name="duplicate", status="warning", detail=(
                f"An earlier version of this invoice, with a different total, was rejected in {run['run_id']}."))
    return _check("duplicate", True, "No earlier invoice matches.")


def vendor_status_check(vendor: Vendor) -> Check:
    return _check("vendor_status", vendor.status == "approved", f"{vendor.name} is {vendor.status}.",
                  rejects=vendor.status == "blocked")


def company_checks(invoice: Invoice, named: List[str], rules: Rules) -> List[Check]:
    """The rules switched on under Settings. A failure asks for a person; it never rejects."""
    checks = []
    if rules.require_po_number and invoice.document_type == "invoice":
        checks.append(_check("po_reference", bool(named), "The invoice names a purchase order." if named else
                             "The invoice names no purchase order. Settings ask for a person to confirm the match."))
    if rules.approval_limit and invoice.document_type == "invoice" and invoice.total_amount is not None:
        below = abs(d(invoice.total_amount)) < d(rules.approval_limit)
        checks.append(_check("approval_limit", below, f"The total of {invoice.total_amount:,.2f} is " + (
            f"below {rules.approval_limit:,.2f}, from which a person must decide." if below
            else f"at or above {rules.approval_limit:,.2f}, so a person must decide.")))
    return checks


def gst_status(vendor: Optional[Vendor]) -> str:
    """As recorded. With no status recorded, a supplier whose GSTIN is on record counts as registered. "" is unknown."""
    if not vendor:
        return ""
    return vendor.gst_status or ("registered" if normalise_ref(vendor.tax_id) else "")


def gst_charged(invoice: Invoice) -> tuple[bool, Decimal]:
    """Whether the invoice charges GST, and the amount it shows (0 when it shows none, as when prices include it)."""
    shown = sum((d(t.amount) for t in invoice.tax_lines if t.amount is not None), Decimal(0))
    charged = any(abs(d(t.amount)) > ROUNDING_TOLERANCE if t.amount is not None else (t.rate_percent or 0) > 0
                  for t in invoice.tax_lines)
    return charged, abs(shown)


def tax_id_check(invoice: Invoice, vendor: Optional[Vendor]) -> Check:
    """The supplier's GSTIN, judged by whether GST is charged and by the supplier's GST status on record.

    Whether a printed GSTIN is the one on record is the supplier identity check's job. A failure here always goes to a
    person, never to rejection: a missing GSTIN can usually be put right by the supplier.
    """
    printed, status = normalise_ref(invoice.vendor_tax_id), gst_status(vendor)
    charged, amount = gst_charged(invoice)
    gst = f"GST of {amount:,.2f}" if amount > ROUNDING_TOLERANCE else "GST"
    name = vendor.name if vendor else "The supplier"

    def result(passed: bool, detail: str) -> Check:
        return Check(name="vendor_tax_id", status="passed" if passed else "failed", detail=detail)

    if "vendor_tax_id" in invoice.unreadable_fields:
        return result(False, "A supplier tax ID is printed but could not be read. A reviewer can type it in from the PDF.")
    if status == "overseas":
        return result(True, f"GST does not apply: {name} is recorded as an overseas supplier.")
    if printed:
        if status in ("unregistered", "exempt"):
            return result(False, f"A GSTIN is printed, but {name} is recorded as {status} for GST. Confirm the supplier's GST "
                                 "status and correct the vendor record.")
        if status == "composition" and charged:
            return result(False, f"{gst} is charged, but {name} is recorded as a composition supplier, who may not charge GST. "
                                 "Ask the supplier for a bill of supply.")
        return result(True, "A supplier tax ID is printed. Supplier identity compares it with the vendor record.")
    if charged:
        return result(False, f"{gst} is charged, but no supplier GSTIN is printed. GST may only be charged on an invoice that "
                             "shows it, so ask the supplier for a corrected tax invoice.")
    if status in ("unregistered", "exempt"):
        return result(True, f"No GSTIN is printed and no GST is charged, as expected: {name} is recorded as {status} for GST.")
    if status:
        return result(False, f"No GSTIN is printed and no GST is charged, but {name} is recorded as {status} for GST. "
                             "Ask the supplier why its GSTIN is missing.")
    return result(False, "No GSTIN is printed and no GST is charged, and the supplier's GST status is not on record. "
                         "Confirm it with the supplier, then record it as vendor_gst_status in the purchase order spreadsheet.")


def supplier_detail_checks(invoice: Invoice, vendor: Vendor) -> List[Check]:
    """The bank account against the supplier's record. Nothing is added when there is nothing to report."""
    checks = []
    printed = [number for number in invoice.bank_accounts if normalise_ref(number)]
    if printed and not vendor.bank_account:
        checks.append(Check(name="bank_details", status="warning", detail=(
            f"The invoice shows a bank account, but none is on record for {vendor.name} to compare it with.")))
    elif printed:
        other = [n for n in printed if normalise_ref(n) != normalise_ref(vendor.bank_account)]
        checks.append(_check("bank_details", not other, (
            f"The bank account ending {normalise_ref(other[0])[-4:]} is not the one on record for {vendor.name}. "
            "Confirm it with the supplier by phone, using a number you already have." if other
            else "The bank account matches the supplier's record.")))
    return checks


def extra_charges_check(invoice: Invoice, agreed: Decimal = Decimal(0)) -> Check:
    """`agreed` is the freight the PO still allows. Other charges are never agreed in advance."""
    freight = d(invoice.freight)
    extra = freight + d(invoice.other_charges)
    if agreed > 0 and extra > ROUNDING_TOLERANCE:
        ok = freight <= agreed + ROUNDING_TOLERANCE and d(invoice.other_charges) <= ROUNDING_TOLERANCE
        return _check("extra_charges", ok, f"Freight of {freight:,.2f} is within the {agreed:,.2f} agreed on the PO." if ok
                      else f"Freight or other charges come to {extra:,.2f}, but the PO allows only {agreed:,.2f} more "
                           "freight and no other charges.")
    return _check("extra_charges", extra <= ROUNDING_TOLERANCE,
                  f"Freight or other charges of {extra:,.2f} are not on the PO." if extra > ROUNDING_TOLERANCE
                  else "No charges outside the PO.")


def po_tax_check(invoice: Invoice, rate: Decimal, agreed: Decimal = Decimal(0)) -> List[Check]:
    """Empty when the invoice does not show enough to compare."""
    if not invoice.tax_lines or invoice.prices_include_tax or invoice.subtotal is None \
            or None in [t.amount for t in invoice.tax_lines]:
        return []
    taxable = d(invoice.subtotal) - abs(d(invoice.discount)) + min(d(invoice.freight), agreed)
    expected = taxable * rate / 100
    stated = sum((d(t.amount) for t in invoice.tax_lines), Decimal(0))
    return [_check("po_tax", stated <= expected + ROUNDING_TOLERANCE,
                   f"Tax {stated:,.2f}; {float(rate):.4g}% as on the PO gives {expected:,.2f}.")]


def multi_po_checks(invoice: Invoice, parts: List[tuple[PurchaseOrder, List[int]]], shares: List[Optional[float]],
                    history: List[dict]) -> List[Check]:
    """Every PO is checked separately on its own lines and share of the total. Charges and tax are checked once."""
    checks, value, tax = [], Decimal(0), Decimal(0)
    for (order, lines), share in zip(parts, shares):
        items = [invoice.line_items[i] for i in lines]
        part = invoice.model_copy(update={"line_items": items, "total_amount": share})
        for check in po_checks(part, order, history, [i + 1 for i in lines], charges=False):
            if order.po_number not in check.detail[:len(order.po_number) + 1]:
                check.detail = f"{order.po_number}: {check.detail}"
            checks.append(check)
        goods = sum(map(line_value, items))
        value, tax = value + goods, tax + goods * d(order.tax_percent)
    agreed = sum((freight_left(order, history) for order, _ in parts), Decimal(0))
    return [*checks, extra_charges_check(invoice, agreed), *po_tax_check(invoice, tax / value, agreed)]


def po_checks(invoice: Invoice, order: PurchaseOrder, history: List[dict], numbers: Optional[List[int]] = None,
              charges: bool = True) -> List[Check]:
    """`numbers` are the line numbers as printed, when `invoice` holds only some of the lines."""
    limit = 1 + d(order.tolerance_percent) / 100
    checks = [_check("po_status", order.status == "open",
                     f"{order.po_number} is {order.status.replace('_', ' ')}.", rejects=order.status == "cancelled")]

    checks.append(_check("currency", invoice.currency == order.currency,
                         f"Invoice is in {invoice.currency}; {order.po_number} is in {order.currency}."))

    if invoice.invoice_date:
        try:
            issued = date.fromisoformat(invoice.invoice_date)
            inside = date.fromisoformat(order.po_date) <= issued <= date.fromisoformat(order.valid_until)
            checks.append(_check("po_validity", inside,
                                 f"Invoice date {issued}; PO runs {order.po_date} to {order.valid_until}."))
        except ValueError:
            pass  # already failed by the invoice_date check

    if invoice.currency != order.currency:  # figures in two currencies say nothing about each other
        return checks + [Check(name=name, status="not_checked", detail=f"Not compared until {invoice.currency or 'the currency'} "
                                                                       f"can be converted to {order.currency}.")
                         for name in ("line_match", "amount")]

    billed_quantity: dict[str, Decimal] = {}
    for run in history:
        if run["status"] == Status.APPROVED:
            for matched, _, billed_lines in allocated(run):
                for code, quantity in billed_lines if matched == order.po_number else []:
                    billed_quantity[code] = billed_quantity.get(code, Decimal(0)) + d(quantity)

    # Line by line, so an overcharge cannot hide inside a total that looks right.
    problems, quantities, dearest, converted = [], {}, Decimal(0), []
    bundled = (len(invoice.line_items) == 1 and len(order.lines) > 1
               and not find_line(invoice.line_items[0], order))
    for number, item in zip(numbers or range(1, len(invoice.line_items) + 1), invoice.line_items):
        ordered = find_line(item, order)
        if bundled:
            problems.append(f"the invoice bundles its items into one line ({item.description}), but {order.po_number} "
                            f"lists {len(order.lines)} items. Ask for an itemised invoice, or confirm what was supplied")
            continue
        if not ordered:
            problems.append(f"line {number} ({item.description or item.product_code}) is not on the PO")
            continue
        if item.quantity is None or item.unit_price is None:
            problems.append(f"line {number} has no quantity or unit price to compare")
            continue
        if item.quantity <= 0 or item.unit_price < 0:
            problems.append(f"line {number} is a credit or zero line; handle it separately")
        if unit_factor(item, ordered) is None:
            problems.append(f"line {number} is billed per {item.unit}, ordered per {ordered.unit}")
        elif item.unit and normalise_unit(item.unit) != normalise_unit(ordered.unit):
            converted.append(f" Line {number}: {item.quantity:g} {item.unit} is {in_po_units(item, ordered).normalize():f} "
                             f"{ordered.unit}.")
        price = net_price(item, invoice, order, ordered)
        if price > d(ordered.unit_price) * limit + ROUNDING_TOLERANCE / 100:
            over = (price / d(ordered.unit_price) - 1) * 100
            problems.append(f"line {number} unit price {price:,.2f} is {over:.1f}% above the PO price "
                            f"{ordered.unit_price:,.2f}")
        dearest = max(dearest, (price / d(ordered.unit_price) - 1) * 100 if ordered.unit_price else Decimal(0))
        quantities[ordered.product_code] = quantities.get(ordered.product_code, Decimal(0)) + in_po_units(item, ordered)
    tracked, missing = [], []
    for line in order.lines:
        total = quantities.get(line.product_code, 0) + billed_quantity.get(line.product_code, 0)
        if line.product_code in quantities and total > d(line.quantity):
            problems.append(f"{line.product_code}: {total.normalize():f} billed to date, only {line.quantity:g} ordered")
        if line.product_code in quantities and line.received_quantity is not None:
            tracked.append(line.product_code)
            if total > d(line.received_quantity):
                missing.append(f"{line.product_code}: {total.normalize():f} billed to date, only "
                               f"{line.received_quantity:g} received")
    if not invoice.line_items:
        problems.append("there are no line items to compare")
    agreed = ("Items and quantities agree with the PO. " + (
        f"The largest unit price difference is +{dearest:.1f}%, within the {order.tolerance_percent:g}% tolerance."
        if dearest >= Decimal("0.05") else "No unit price is above the PO.")) + "".join(converted)
    checks.append(_check("line_match", not problems, _sentence(problems) if problems else agreed))

    if tracked:
        checks.append(_check("goods_receipt", not missing, _sentence(missing) if missing
                             else "Everything billed to date has been received."))

    if charges:
        agreed = freight_left(order, history)
        checks += [extra_charges_check(invoice, agreed), *po_tax_check(invoice, d(order.tax_percent), agreed)]

    if invoice.total_amount is None:
        checks.append(Check(name="amount", status="not_checked", detail="There is no total to compare."))
    else:
        billed = billed_amounts([order], history)[order.po_number]
        cumulative = billed + d(invoice.total_amount)
        variance = (cumulative / d(order.total) - 1) * 100
        detail = (f"Already invoiced {billed:,.2f} + this invoice {invoice.total_amount:,.2f} = {cumulative:,.2f} "
                  f"against a PO of {order.total:,.2f}")
        ok = cumulative <= d(order.total) * limit + ROUNDING_TOLERANCE
        detail += (f" ({variance:+.1f}%, {'within' if ok else 'over'} the {order.tolerance_percent:g}% tolerance)."
                   if variance >= Decimal("0.05") or not ok
                   else f" (remaining {max(d(order.total) - cumulative, Decimal(0)):,.2f}).")
        checks.append(_check("amount", ok, detail))
    return checks
