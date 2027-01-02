"""How each supplier's invoices have gone. Worked out from saved runs and purchase orders, without a model. No Streamlit here."""

from collections import Counter
from typing import NamedTuple

from apkit.matching import find_line, in_po_units, net_price, unit_factor
from apkit.models import Invoice, PurchaseOrder, Vendor

from . import insight

UNLISTED = "Not on list"
SAME = 0.0005  # a smaller price difference than this is rounding


class Price(NamedTuple):
    """One billed line beside its order line, both before tax and in the order's unit and currency."""
    run: dict
    order: str
    code: str
    item: str
    agreed: float
    billed: float
    quantity: float

    @property
    def gap(self) -> float:
        return self.billed / self.agreed - 1


class Card(NamedTuple):
    key: str  # the vendor ID, or the name as printed when the supplier is not on the vendor list
    name: str
    vendor: Vendor | None
    runs: list[dict]  # newest first
    orders: list[PurchaseOrder]
    prices: list[Price]

    @property
    def status(self) -> str:
        return self.vendor.status.capitalize() if self.vendor else UNLISTED

    @property
    def first_time(self) -> float | None:
        """The share approved without a person or a corrected version. None before the first invoice."""
        return sum(r["status"] == "approved" and not r.get("review") and not r.get("correction") for r in self.runs) / len(self.runs) if self.runs else None

    @property
    def gap(self) -> float | None:
        """How far prices are above the orders, weighted by what was billed. None when no line could be compared."""
        agreed = sum(p.agreed * p.quantity for p in self.prices)
        return sum(p.billed * p.quantity for p in self.prices) / agreed - 1 if agreed else None

    @property
    def problems(self) -> list[tuple[str, int]]:
        return insight.exception_counts(self.runs)

    @property
    def waiting(self) -> int:
        return len(insight.waiting(self.runs))

    @property
    def open_orders(self) -> list[PurchaseOrder]:
        return [o for o in self.orders if o.status == "open"]

    @property
    def printed(self) -> list[str]:
        """The names on its invoices, which the Invoices page filters by."""
        return sorted({insight.vendor(r) for r in self.runs})


def prices(run: dict) -> list[Price]:
    """Billed prices against the order. A repeat of an earlier invoice is left out, so nothing is counted twice."""
    raw = run["invoice"]
    if not raw or raw["document_type"] != "invoice" or "duplicate" in insight.failed(run):
        return []
    parts = [(a["purchase_order"], a["lines"]) for a in run.get("allocations") or []]
    if not parts and run.get("purchase_order"):
        parts = [(run["purchase_order"], range(len(raw["line_items"])))]
    invoice, found = Invoice(**raw), []
    for stored, lines in parts:
        order, rate = PurchaseOrder(**stored), run.get("exchange_rate")
        if order.vendor_id != run.get("vendor_key") or (invoice.currency != order.currency and not rate):
            continue  # another supplier's order, or prices in two currencies
        for item in (invoice.line_items[i] for i in lines):
            line = find_line(item, order)
            if not line or not line.unit_price or item.unit_price is None or (item.quantity or 0) <= 0 or unit_factor(item, line) is None:
                continue
            found.append(Price(run, order.po_number, line.product_code, line.description, line.unit_price,
                               float(net_price(item, invoice, order, line)) * (rate or 1), float(in_po_units(item, line))))
    return found


def cards(vendors: list[Vendor], orders: list[PurchaseOrder], history: list[dict]) -> list[Card]:
    """Every supplier with an order or an invoice. Documents that are not invoices, such as quotations, are left out."""
    runs: dict[str, list[dict]] = {}
    for run in history:
        if run.get("vendor_key") and insight.field(run, "document_type") in ("invoice", "credit_note"):
            runs.setdefault(run["vendor_key"], []).append(run)
    placed: dict[str, list[PurchaseOrder]] = {}
    for order in orders:
        placed.setdefault(order.vendor_id, []).append(order)
    known = {v.vendor_id: v for v in vendors}
    found = []
    for key in {**placed, **runs}:
        vendor, own = known.get(key), runs.get(key, [])
        name = vendor.name if vendor else insight.vendor(own[0]) if own else "Unknown supplier"
        found.append(Card(key, name, vendor, own, placed.get(key, []), [p for r in own for p in prices(r)]))
    return found


def by_item(card: Card) -> list[dict]:
    """Each item that was billed: the agreed price, the latest and the highest billed. The furthest above the order comes first."""
    items: dict[tuple, list[Price]] = {}
    for price in card.prices:  # newest first, like the runs
        items.setdefault((price.order, price.code), []).append(price)
    rows = [{"order": order, "code": code, "item": found[0].item, "agreed": found[0].agreed, "latest": found[0].billed,
             "highest": max(p.billed for p in found), "gap": max(p.gap for p in found), "invoices": len({p.run["run_id"] for p in found})}
            for (order, code), found in items.items()]
    return sorted(rows, key=lambda r: (-r["gap"], r["item"].lower()))


def gap_text(gap: float | None) -> str:
    return "–" if gap is None else "As ordered" if abs(gap) < SAME else f"{gap:+.1%}"


def approved_value(card: Card) -> Counter:
    """What was approved, by currency. A credit note takes away."""
    totals = Counter()
    for run in card.runs:
        if run["status"] == "approved" and insight.amount(run) is not None:
            totals[insight.field(run, "currency") or ""] += insight.amount(run)
    return totals
