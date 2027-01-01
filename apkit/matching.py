"""Identify the vendor and the purchase order. Exact rules only; nothing is guessed."""

import re
from decimal import Decimal
from difflib import SequenceMatcher
from typing import List, Optional

from .models import Check, Invoice, LineItem, POLine, PurchaseOrder, Vendor
from .policy import DESCRIPTION_SIMILARITY, ROUNDING_TOLERANCE

SUFFIXES = {"private": "pvt", "limited": "ltd", "company": "co"}
UNITS = {"units": "unit", "nos": "unit", "no": "unit", "pcs": "unit", "pc": "unit", "each": "unit",
         "trips": "trip", "months": "month", "reams": "ream", "rolls": "roll", "boxes": "box", "cartons": "carton",
         "packs": "pack", "dozens": "dozen", "doz": "dozen", "kgs": "kg", "kilogram": "kg", "kilograms": "kg",
         "grams": "g", "gram": "g", "gm": "g", "tonnes": "tonne", "mt": "tonne", "litres": "litre", "liter": "litre",
         "liters": "litre", "ltr": "litre", "l": "litre", "metre": "m", "metres": "m", "meter": "m", "meters": "m"}
# Fixed conversions. Anything else, such as units in a box, must be stated on the PO.
SIZES = {("dozen", "unit"): 12, ("gross", "unit"): 144, ("tonne", "kg"): 1000, ("kg", "g"): 1000,
         ("litre", "ml"): 1000, ("m", "cm"): 100, ("m", "mm"): 1000}
TAX_CODE = re.compile(r"\d{4}|\d{6}|\d{8}")  # the shape of an HSN or SAC code


def d(value) -> Decimal:
    return Decimal(str(value or 0))


def normalise_name(name: Optional[str]) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower()).split()
    return " ".join(SUFFIXES.get(word, word) for word in words)


def normalise_ref(reference: Optional[str]) -> str:
    """'po 1001', 'PO-1001' and 'PO1001' are the same reference."""
    return re.sub(r"[^A-Z0-9]", "", (reference or "").upper())


def normalise_unit(unit: Optional[str]) -> str:
    cleaned = (unit or "").lower().strip(" .")
    return UNITS.get(cleaned, cleaned)


def identify_vendor(invoice: Invoice, vendors: List[Vendor]) -> tuple[Optional[Vendor], Check]:
    """A vendor is identified by an exact (normalised) name or alias, confirmed by tax ID if printed."""
    name, tax_id = normalise_name(invoice.vendor_name), normalise_ref(invoice.vendor_tax_id)
    by_name = [v for v in vendors if name and name in {normalise_name(n) for n in [v.name, *v.aliases]}]
    by_tax = [v for v in vendors if tax_id and normalise_ref(v.tax_id) == tax_id]

    def result(vendor, status, detail):
        return vendor, Check(name="vendor_identity", status=status, detail=detail)

    if len(by_name) == 1:
        vendor = by_name[0]
        if tax_id and vendor.tax_id and normalise_ref(vendor.tax_id) != tax_id:
            return result(vendor, "failed", f"Tax ID {invoice.vendor_tax_id} does not match the record for "
                                            f"{vendor.name} ({vendor.tax_id}).")
        return result(vendor, "passed", f"{invoice.vendor_name} is vendor {vendor.vendor_id} ({vendor.name}).")
    if len(by_tax) == 1:
        return result(by_tax[0], "failed", f"Tax ID belongs to {by_tax[0].name}, but the invoice name is "
                                           f"'{invoice.vendor_name}'. Confirm the supplier.")
    return result(None, "failed", f"'{invoice.vendor_name}' is not in the vendor list.")


def find_line(item: LineItem, order: PurchaseOrder) -> Optional[POLine]:
    """By product code, or else by description.

    With no code, or only a tax classification code, a similar description is enough. Any other unknown code may
    mean a different product, so then the description must be the same.
    """
    code = normalise_ref(item.product_code)
    if code and (exact := next((l for l in order.lines if normalise_ref(l.product_code) == code), None)):
        return exact
    text = _plain(item.description)
    needed = DESCRIPTION_SIMILARITY if not code or TAX_CODE.fullmatch(code) else 1
    scored = [(SequenceMatcher(None, text, _plain(l.description)).ratio(), l) for l in order.lines
              if text and not _different_sizes(text, l.description)]
    best = max((score for score, _ in scored), default=0)
    found = [line for score, line in scored if score == best]
    return found[0] if best >= needed and len(found) == 1 else None


def line_similarity(item: LineItem, line: POLine) -> float:
    """1 when the product codes match, or else how alike the descriptions are."""
    if normalise_ref(item.product_code) and normalise_ref(item.product_code) == normalise_ref(line.product_code):
        return 1.0
    return SequenceMatcher(None, _plain(item.description), _plain(line.description)).ratio()


def _plain(text: Optional[str]) -> str:
    return " ".join((text or "").lower().split())


def _different_sizes(a: str, b: str) -> bool:
    """'Hex Bolt M8' and 'Hex Bolt M10' read alike but are different items."""
    one, two = (set(re.findall(r"\d+", text)) for text in (a, b))
    return bool(one - two and two - one)


def unit_factor(item: LineItem, line: POLine) -> Optional[Decimal]:
    """How many PO units are in one invoiced unit. None if that is not known."""
    billed, ordered = normalise_unit(item.unit), normalise_unit(line.unit)
    if not billed or billed == ordered:
        return Decimal(1)
    if line.pack_size and billed == normalise_unit(line.pack_unit):
        return d(line.pack_size)
    if (billed, ordered) in SIZES:
        return Decimal(SIZES[billed, ordered])
    return 1 / Decimal(SIZES[ordered, billed]) if (ordered, billed) in SIZES else None


def in_po_units(item: LineItem, line: POLine) -> Decimal:
    """The invoiced quantity, in the PO's unit where the conversion is known."""
    return d(item.quantity) * (unit_factor(item, line) or 1)


def net_price(item: LineItem, invoice: Invoice, order: PurchaseOrder, line: Optional[POLine] = None) -> Decimal:
    """Unit price as on the PO: without tax, and per PO unit when `line` is given."""
    price = d(item.unit_price) / (1 + d(order.tax_percent) / 100 if invoice.prices_include_tax else 1)
    return price / ((unit_factor(item, line) if line else None) or 1)


def line_value(item: LineItem) -> Optional[Decimal]:
    if item.line_total is not None:
        return d(item.line_total)
    return None if item.quantity is None or item.unit_price is None else d(item.quantity) * d(item.unit_price)


def po_references(invoice: Invoice) -> List[str]:
    """Every different PO the invoice names, in its header or on a line."""
    named = [invoice.po_number, *invoice.additional_po_numbers, *(item.po_number for item in invoice.line_items)]
    different = {}
    for number in named:
        if normalise_ref(number):
            different.setdefault(normalise_ref(number), number)
    return list(different.values())


def _fits(invoice: Invoice, order: PurchaseOrder, billed: Decimal) -> bool:
    """Could this invoice plausibly belong to this PO?"""
    limit = 1 + d(order.tolerance_percent) / 100
    for item in invoice.line_items:
        ordered = find_line(item, order)
        if not ordered or in_po_units(item, ordered) > d(ordered.quantity):
            return False
        if net_price(item, invoice, order, ordered) > d(ordered.unit_price) * limit + Decimal("0.01"):
            return False
    remaining = d(order.total) * limit - billed
    return bool(invoice.line_items) and d(invoice.total_amount) <= remaining + ROUNDING_TOLERANCE


def match_po(invoice: Invoice, vendor: Optional[Vendor], orders: List[PurchaseOrder],
             billed: dict[str, Decimal]) -> tuple[Optional[PurchaseOrder], Check, List[str]]:
    """Returns (matched PO, check, candidate PO numbers). `billed` is money already invoiced per PO."""
    candidates = [
        p for p in orders
        if vendor and p.vendor_id == vendor.vendor_id and p.status == "open" and p.currency == invoice.currency
        and _fits(invoice, p, billed.get(p.po_number, Decimal(0)))
    ]
    numbers = [p.po_number for p in candidates]

    def result(order, status, detail):
        return order, Check(name="po_match", status=status, detail=detail), numbers

    named = po_references(invoice)
    reference = normalise_ref(named[0]) if named else ""
    if reference:
        order = next((p for p in orders if normalise_ref(p.po_number) == reference), None)
        if not order:
            hint = f" Possible POs for a reviewer: {', '.join(numbers)}." if numbers else ""
            return result(None, "failed", f"PO reference {named[0]} does not exist.{hint}")
        if not vendor or order.vendor_id != vendor.vendor_id:
            return result(order, "failed", f"{order.po_number} was not issued to this supplier.")
        return result(order, "passed", f"Exact PO reference {order.po_number}.")

    if len(candidates) == 1:
        return result(candidates[0], "passed", f"No PO reference on the invoice. Only {numbers[0]} matches the "
                                               "supplier, items, prices, quantities and remaining balance.")
    if candidates:
        return result(None, "failed", f"No PO reference, and {len(candidates)} POs fit: {', '.join(numbers)}. "
                                      "A reviewer must choose.")
    return result(None, "failed", "No PO reference, and no open PO fits this invoice.")


def allocate(invoice: Invoice, vendor: Optional[Vendor],
             orders: List[PurchaseOrder]) -> tuple[List[tuple[PurchaseOrder, List[int]]], Check]:
    """For an invoice that names several POs: which lines (counted from 0) belong to which PO.

    A line goes to the PO printed beside it, or else to the only named PO that has the item. If any line or PO is
    left in doubt, nothing is allocated and a reviewer decides.
    """
    by_ref = {normalise_ref(p.po_number): p for p in orders}
    named, found, problems = po_references(invoice), [], []
    for reference in named:
        order = by_ref.get(normalise_ref(reference))
        if not order:
            problems.append(f"PO reference {reference} does not exist")
        elif not vendor or order.vendor_id != vendor.vendor_id:
            problems.append(f"{order.po_number} was not issued to this supplier")
        else:
            found.append(order)

    parts = {order.po_number: [] for order in found}
    if not problems:
        listed = ", ".join(parts)
        for index, item in enumerate(invoice.line_items):
            label = f"line {index + 1} ({item.description or item.product_code})"
            if item.po_number and normalise_ref(item.po_number):
                fits = [by_ref[normalise_ref(item.po_number)]]
            else:
                fits = [order for order in found if find_line(item, order)]
            if len(fits) == 1:
                parts[fits[0].po_number].append(index)
            else:
                problems.append(f"{label} could belong to {' or '.join(o.po_number for o in fits)}" if fits
                                else f"{label} is not on any of {listed}")
            if line_value(item) is None:
                problems.append(f"{label} has no value, so the total cannot be divided between the POs")
        if not problems:
            for order in found:
                if sum(line_value(invoice.line_items[i]) for i in parts[order.po_number]) <= 0:
                    problems.append(f"no billed line belongs to {order.po_number}")

    if problems:
        text = "; ".join(problems)
        return [], Check(name="po_match", status="failed", detail=f"The invoice names {len(named)} POs, and they cannot "
                                                                  f"all be matched: {text}. A reviewer must decide.")
    lines = "; ".join(f"{number} for line{'s' if len(at) > 1 else ''} {', '.join(str(i + 1) for i in at)}"
                      for number, at in parts.items())
    return ([(order, parts[order.po_number]) for order in found],
            Check(name="po_match", status="passed", detail=f"The invoice covers {len(found)} POs: {lines}."))
