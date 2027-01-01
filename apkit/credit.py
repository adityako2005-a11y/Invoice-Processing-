"""Credit notes: check one against the invoice it reduces, and give the money and quantity back to the PO."""

from decimal import Decimal
from typing import List

from .matching import d, find_line, in_po_units, line_value, net_price, normalise_ref
from .models import Check, Invoice, PurchaseOrder
from .policy import ROUNDING_TOLERANCE, Status
from .rules import convert, split_total

AMOUNTS = ("subtotal", "discount", "freight", "other_charges", "total_amount")


def _positive(value):
    return None if value is None else abs(value)


def unsigned(credit: Invoice) -> Invoice:
    """Suppliers print credits as negative or as positive numbers. A credit note is handled here as positive ones."""
    if credit.total_amount is None or credit.total_amount >= 0:
        return credit
    return credit.model_copy(update={
        **{f: _positive(getattr(credit, f)) for f in AMOUNTS},
        "line_items": [i.model_copy(update={f: _positive(getattr(i, f)) for f in ("quantity", "unit_price", "line_total")})
                       for i in credit.line_items],
        "tax_lines": [t.model_copy(update={"amount": _positive(t.amount)}) for t in credit.tax_lines]})


def _failed(name: str, detail: str) -> Check:
    return Check(name=name, status="failed", detail=detail)


def credit_checks(credit: Invoice, key: str, history: List[dict], result: dict) -> List[Check]:
    """Stores the effect on the PO in `result`, as negative amounts and quantities."""
    numbers = list(dict.fromkeys(n for n in credit.credited_invoice_numbers if normalise_ref(n)))
    if len(numbers) != 1:
        return [_failed("credit_match", f"The credit note names {len(numbers)} invoices. A reviewer must say which one it "
                                        "reduces." if numbers else "The credit note does not say which invoice it reduces.")]
    original = next((r for r in history if r["status"] == Status.APPROVED and r.get("vendor_key") == key and r.get("invoice")
                     and r["invoice"]["document_type"] == "invoice"
                     and normalise_ref(r["invoice"]["invoice_number"]) == normalise_ref(numbers[0])), None)
    if not original:
        return [_failed("credit_match", f"No approved invoice {numbers[0]} from this supplier was found.")]
    billed = Invoice(**original["invoice"])
    if credit.currency != billed.currency:
        return [_failed("credit_match", f"The credit note is in {credit.currency}, but invoice {numbers[0]} is in "
                                        f"{billed.currency}.")]

    snapshots = [a["purchase_order"] for a in original.get("allocations") or []] or [original["purchase_order"]]
    orders = [PurchaseOrder(**s) for s in snapshots]
    parts = {order.po_number: [] for order in orders}
    for index, item in enumerate(credit.line_items):
        fits = orders if len(orders) == 1 else [o for o in orders if find_line(item, o)]
        if len(fits) != 1 or (len(orders) > 1 and line_value(item) is None):
            return [_failed("credit_match", f"Line {index + 1} ({item.description or item.product_code}) cannot be placed on one "
                                            f"of the POs of invoice {numbers[0]}: {', '.join(parts)}.")]
        parts[fits[0].po_number].append(index)
    used = [(o, parts[o.po_number]) for o in orders if parts[o.po_number] or len(orders) == 1]
    if not used:
        return [_failed("credit_match", f"The credit note has no lines, and invoice {numbers[0]} covers several POs.")]

    checks = [Check(name="credit_match", status="passed", detail=(
        f"Reduces invoice {billed.invoice_number}, approved in {original['run_id']} on "
        f"{', '.join(o.po_number for o, _ in used)}."))]
    earlier = [r for r in history if r["status"] == Status.APPROVED and r.get("credited_run") == original["run_id"]]
    if credit.total_amount is None:
        checks.append(Check(name="credit_amount", status="not_checked", detail="There is no total to compare."))
    else:
        before = sum((abs(d(r["invoice"]["total_amount"])) for r in earlier), Decimal(0))
        together = before + d(credit.total_amount)
        ok = 0 < d(credit.total_amount) and together <= d(billed.total_amount) + ROUNDING_TOLERANCE
        checks.append(Check(name="credit_amount", status="passed" if ok else "failed", detail=(
            f"Already credited {before:,.2f} + this credit {credit.total_amount:,.2f} = {together:,.2f} "
            f"against an invoice of {billed.total_amount:,.2f}.")))

    # At the price originally billed, goods came back. At any lower price, only money did.
    problems, returned = [], {o.po_number: {} for o in orders}
    for order, lines in used:
        sold, prices = {}, {}
        for item in billed.line_items:
            if (line := find_line(item, order)) and item.quantity is not None:
                sold[line.product_code] = sold.get(line.product_code, Decimal(0)) + in_po_units(item, line)
                prices[line.product_code] = net_price(item, billed, order, line)
        back = {}
        for run in earlier:
            for entry in run.get("allocations") or [run]:
                if (entry.get("po_number") or entry.get("matched_po")) == order.po_number:
                    for code, quantity in entry["billed_lines"]:
                        back[code] = back.get(code, Decimal(0)) - d(quantity)
        for index in lines:
            item = credit.line_items[index]
            line = find_line(item, order)
            if not line or item.quantity is None or item.unit_price is None:
                continue
            if line.product_code not in sold:
                problems.append(f"line {index + 1} ({item.description or item.product_code}) was not on that invoice")
                continue
            price, was = net_price(item, credit, order, line), prices[line.product_code]
            if price > was * Decimal("1.01"):
                problems.append(f"line {index + 1} credits {price:,.2f} each, but {was:,.2f} was billed")
            if price >= was * Decimal("0.99"):
                now = returned[order.po_number]
                now[line.product_code] = now.get(line.product_code, Decimal(0)) + in_po_units(item, line)
        for code, quantity in returned[order.po_number].items():
            if quantity + back.get(code, 0) > sold[code]:
                problems.append(f"{code}: {(quantity + back.get(code, 0)).normalize():f} returned to date, only "
                                f"{sold[code].normalize():f} billed")
    text = "; ".join(problems)
    goods = any(returned.values())
    checks.append(_failed("credit_lines", text[0].upper() + text[1:] + ".") if problems else Check(
        name="credit_lines", status="passed", detail="The credited items and prices agree with the invoice." if goods
        else "No goods were returned, so only the amount goes back to the PO."))

    rate = original.get("exchange_rate")
    result.update(credited_run=original["run_id"], exchange_rate=rate)
    working = convert(credit, rate, orders[0].currency) if rate else credit
    lines_back = {number: [(code, -float(q)) for code, q in codes.items()] for number, codes in returned.items()}
    if len(orders) == 1:
        order = orders[0]
        result.update(matched_po=order.po_number, purchase_order=order.model_dump(), billed_lines=lines_back[order.po_number],
                      billed_amount=None if working.total_amount is None else -working.total_amount)
    else:
        shares = split_total(working, used)
        result["allocations"] = [{
            "po_number": order.po_number, "amount": None if share is None else -share, "lines": lines,
            "purchase_order": order.model_dump(), "billed_lines": lines_back[order.po_number], "freight": 0.0,
        } for (order, lines), share in zip(used, shares)]
    return checks
