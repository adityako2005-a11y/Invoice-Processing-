"""The money and quantity problems in a decision, as figures to put side by side. No Streamlit here.

They are taken from the wording the checks recorded, so the screen can never disagree with the decision.
"""

import re
from typing import NamedTuple

_N = r"([\d.,]*\d)"
_PO = r"(?:(?P<po>[^\s:]+): )?"
_PATTERNS = {
    "amount": re.compile(_PO + rf"Already invoiced {_N} \+ this invoice {_N} = {_N} against a PO of {_N} \(\+([\d.]+)%, over the ([\d.]+)% tolerance\)"),
    "price": re.compile(_PO + rf"[Ll]ine (\d+) unit price {_N} is ([\d.]+)% above the PO price {_N}"),
    "tax": re.compile(_PO + rf"Tax {_N}; ([\d.]+)% as on the PO gives {_N}"),
    "quantity": re.compile(rf"(?P<po>)(.+): {_N} billed to date, only {_N} (ordered|received)"),
    "charge": re.compile(_PO + rf"Freight or other charges of {_N} are not on the PO"),
}
FOLDED = 3  # more than this of one kind are counted in one line instead of listed


class Row(NamedTuple):
    kind: str
    label: str
    note: str
    invoice: float
    expected: float | None
    percent: float | None  # how far the invoice is above what was expected
    limit: float | None = None  # the tolerance, in percent, where one applies
    item: str = ""  # the line number or product code it is about

    @property
    def excess(self) -> float:
        return self.invoice - (self.expected or 0)


def _value(text: str) -> float:
    return float(text.replace(",", ""))


def _above(value: float, expected: float) -> float | None:
    return (value / expected - 1) * 100 if expected else None


def _row(finding: str, items: list[dict], limits: dict[str | None, float]) -> Row | None:
    for kind, pattern in _PATTERNS.items():
        if not (found := pattern.match(finding)):
            continue
        po, parts = found["po"] or None, [g for g in found.groups()][1:]
        on = f" on {po}" if po else ""
        if kind == "amount":
            return Row(kind, f"Total billed{on or ' on the PO'}", "", _value(parts[2]), _value(parts[3]), float(parts[4]), float(parts[5]))
        if kind == "price":
            index = int(parts[0]) - 1
            item = (items[index]["description"] or "") if index < len(items) else ""
            return Row(kind, f"Unit price, line {parts[0]}", item, _value(parts[1]), _value(parts[3]), float(parts[2]),
                       limits.get(po, limits.get(None)), parts[0])
        if kind == "tax":
            return Row(kind, "Tax", f"{parts[1]}% on the PO", _value(parts[0]), _value(parts[2]), _above(_value(parts[0]), _value(parts[2])))
        if kind == "quantity":
            billed, allowed = _value(parts[1]), _value(parts[2])
            return Row(kind, "Quantity billed", f"{parts[0]}, against quantity {parts[3]}", billed, allowed, _above(billed, allowed), item=parts[0])
        return Row(kind, "Freight or other charges", "Not agreed on the PO", _value(parts[0]), None, None)
    return None


def compare(findings: list[str], result: dict) -> tuple[list[Row], list[str]]:
    """The findings that are a comparison of two figures, and the rest as they were."""
    items = (result["invoice"] or {}).get("line_items") or []
    limits = {part["po_number"]: part["purchase_order"]["tolerance_percent"] for part in result.get("allocations") or []}
    if result.get("purchase_order"):
        limits[None] = result["purchase_order"]["tolerance_percent"]
    pairs = [(text, _row(text, items, limits)) for text in findings]
    kinds = [row.kind for _, row in pairs if row]
    listed = {kind for kind in kinds if kinds.count(kind) <= FOLDED}
    rows = sorted((row for _, row in pairs if row and row.kind in listed), key=lambda r: list(_PATTERNS).index(r.kind))
    return rows, [text for text, row in pairs if not row or row.kind not in listed]


def focus(rows: list[Row]) -> Row | None:
    """The one figure that matters most: money over the PO, then the dearest price, then the rest."""
    if not rows:
        return None
    first = rows[0].kind
    return max((row for row in rows if row.kind == first), key=lambda r: r.percent or 0)
