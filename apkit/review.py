"""Record a person's decision on an invoice that is pending review."""

import math
import re
from datetime import date, datetime, timezone

from . import followup, refdata, settings, storage
from .database import Database, locked
from .matching import normalise_ref, po_references
from .models import Invoice
from .pipeline import run_checks
from .policy import NEXT_ACTION, REVIEW_CANNOT_OVERRIDE, Status

AMOUNTS = ("subtotal", "discount", "freight", "other_charges", "total_amount")
LINE_FIELDS = ("description", "product_code", "quantity", "unit", "unit_price", "line_total")
TAX_FIELDS = ("name", "rate_percent", "amount")
NUMBERS = {*AMOUNTS, "quantity", "unit_price", "line_total", "rate_percent", "amount"}
CORRECTABLE = ("vendor_name", "invoice_number", "invoice_date", "due_date", "currency", "po_number", *AMOUNTS,
               "vendor_tax_id",  # only when it is printed; a missing one needs a corrected invoice
               "credited_invoice_number",  # the invoice that a credit note reduces
               "exchange_rate",  # units of the PO's currency for one unit of the invoice's
               "line_pos")  # line_pos: a PO number, or None for po_number, for each line in order
# One value inside a list, counted from 1: line_2_quantity, tax_1_amount, bank_account_1
_INSIDE = re.compile(r"(line|tax|bank_account)_(\d+)(?:_(\w+))?")
_LISTS = {"line": ("line_items", LINE_FIELDS), "tax": ("tax_lines", TAX_FIELDS), "bank_account": ("bank_accounts", (None,))}


class ReviewError(Exception):
    """The decision was not saved. The message says why."""


def review(run_id: str, reviewer: str, approve: bool, reason: str, corrections: dict | None = None,
           db: Database = storage.DEFAULT_DB) -> dict:
    """Approving applies the corrections and runs every check again on current data."""
    reviewer, reason = reviewer.strip(), reason.strip()
    if not reviewer or not reason:
        raise ReviewError("Enter your name and a reason.")
    if unknown := [f for f in corrections or {} if f not in CORRECTABLE and not _inside(f)]:
        raise ReviewError("These cannot be corrected: " + ", ".join(unknown))

    rules = settings.load(db)
    with locked(db) as ledger:
        history = storage.read(ledger)
        run = next((r for r in history if r["run_id"] == run_id), None)
        if not run or run["status"] != Status.PENDING_REVIEW:
            raise ReviewError("This invoice is no longer pending review.")
        system = {k: run[k] for k in ("status", "message", "invoice", "checks", "matched_po")}
        system["allocations"] = run.get("allocations", [])
        changes, overridden = [], []
        if approve:
            others = [r for r in history if r["run_id"] != run_id]
            changes, overridden = _recheck(run, corrections or {}, others, rules)

        status = Status.APPROVED if approve else Status.REJECTED
        message = f"{'Cleared' if approve else 'Rejected'} by {reviewer}: {reason}"
        if overridden:
            message += f" (Accepted despite: {', '.join(overridden).replace('_', ' ')}.)"
        run.update(status=status.value, message=message, next_action=NEXT_ACTION[status], review={
            "reviewer": reviewer, "decision": status.value, "reason": reason, "changes": changes,
            "overridden_checks": overridden, "system_decision": system,
            "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        storage.write(ledger, int(run_id.rsplit("-", 1)[1]), run)
        original = followup.original_of(run, history) if approve else None
        if original and original["status"] == Status.PENDING_REVIEW:  # a correction was accepted, so the first version is settled
            storage.write(ledger, int(original["run_id"].rsplit("-", 1)[1]), followup.replace(original, run))
    return run


def _inside(field: str) -> tuple[str, int, str | None] | None:
    """The list a value is in, its place there and its name, or None when the field is not inside a list."""
    found = _INSIDE.fullmatch(field)
    if not found or found[3] not in _LISTS[found[1]][1]:
        return None
    return _LISTS[found[1]][0], int(found[2]) - 1, found[3]


def _check_value(field: str, value) -> None:
    inside = _inside(field)
    name = (inside[2] if inside else field) or field
    if name in NUMBERS and not (isinstance(value, (int, float)) and math.isfinite(value)):
        raise ReviewError(f"Enter a number for {field.replace('_', ' ')}.")
    if name in ("invoice_date", "due_date"):
        try:
            date.fromisoformat(value)
        except ValueError:
            raise ReviewError(f"Enter the {name.replace('_', ' ')} as YYYY-MM-DD.") from None
    if name == "currency" and not re.fullmatch("[A-Z]{3}", value):
        raise ReviewError("Enter the currency as its three-letter code, such as INR.")


def _correct_inside(old: dict, by_line: dict, corrections: dict) -> list[dict]:
    """Puts corrected line, tax and bank values into `by_line`, the invoice fields to replace. Returns what changed."""
    changes = []
    for field, value in corrections.items():
        name, index, part = _inside(field)
        if not 0 <= index < len(old.get(name) or []):
            raise ReviewError(f"The invoice has no {field.replace('_', ' ')}.")
        was = old[name][index] if part is None else old[name][index].get(part)
        if value in (None, "") or value == was:
            continue
        _check_value(field, value)
        items = by_line[name] = list(by_line.get(name, old[name]))
        items[index] = value if part is None else {**items[index], part: value}
        changes.append({"field": field, "from": was, "to": value})
    return changes


def _recheck(run: dict, corrections: dict, others: list[dict], rules: settings.Rules) -> tuple[list[dict], list[str]]:
    old = run["invoice"]
    line_pos = corrections.get("line_pos")
    rate, credited = corrections.get("exchange_rate"), corrections.get("credited_invoice_number")
    if rate is not None and not (math.isfinite(rate) and rate > 0):
        raise ReviewError("The exchange rate must be more than zero.")
    inside = {f: v for f, v in corrections.items() if _inside(f)}
    corrections = {f: v for f, v in corrections.items() if f in old}
    main = corrections.get("po_number") or run["matched_po"]
    corrections = {f: v for f, v in corrections.items() if v not in (None, "") and v != old[f]}
    if "vendor_tax_id" in corrections and not old["vendor_tax_id"] and "vendor_tax_id" not in old["unreadable_fields"]:
        raise ReviewError("The supplier tax ID can be typed in only when it is printed. "
                          "If it is missing, ask the supplier for a corrected invoice.")
    for field, value in corrections.items():
        _check_value(field, value)
    if line_pos and any(line_pos):
        corrections.pop("po_number", None)
        orders_changed, by_line = _assign_lines(run, [chosen or main for chosen in line_pos])
    elif "po_number" in corrections:  # the whole invoice goes on this PO, whatever its lines said
        orders_changed, by_line = [], {"additional_po_numbers": [], "line_items": [
            {**item, "po_number": None} for item in old["line_items"]]}
    else:
        orders_changed, by_line = [], {}
    changes = [{"field": f, "from": old[f], "to": v} for f, v in corrections.items()] + orders_changed
    changes += _correct_inside(old, by_line, inside)
    if credited and [credited] != old.get("credited_invoice_numbers"):
        by_line["credited_invoice_numbers"] = [credited]
        changes.append({"field": "credited_invoice_number",
                        "from": ", ".join(old.get("credited_invoice_numbers") or []) or None, "to": credited})
    unreadable = [f for f in old["unreadable_fields"] if f not in corrections]
    invoice = Invoice(**{**old, **corrections, **by_line, "unreadable_fields": unreadable})

    try:
        vendors, orders = refdata.load()
    except (OSError, ValueError) as error:
        raise ReviewError(f"Reference data is unavailable: {error}") from error
    run["invoice"] = invoice.model_dump()
    checks = run_checks(invoice, run["file_hash"], vendors, orders, others, run, rate, rules)
    if run["exchange_rate"] and run["invoice"]["document_type"] == "invoice":
        changes.append({"field": "exchange_rate", "from": None, "to": f"{run['exchange_rate']:g}"})
    failed = [c for c in checks if c.status == "failed"]
    blocking = [c for c in failed if c.rejects or c.name in REVIEW_CANNOT_OVERRIDE]
    if blocking:
        raise ReviewError("This cannot be approved yet. " + " ".join(c.detail for c in blocking))
    return changes, list(dict.fromkeys(c.name for c in failed))


def _assign_lines(run: dict, chosen: list[str | None]) -> tuple[list[dict], dict]:
    """The reviewer's PO for every line. Returns what changed, and the invoice fields to replace."""
    old = run["invoice"]
    if len(chosen) != len(old["line_items"]) or not all(chosen):
        raise ReviewError("Choose a purchase order for every line.")
    before = [item.get("po_number") or run["matched_po"] for item in old["line_items"]]
    for part in run.get("allocations") or []:
        for index in part["lines"]:
            before[index] = part["po_number"]
    changes = [{"field": f"line_{n}_po_number", "from": was, "to": now}
               for n, (was, now) in enumerate(zip(before, chosen), 1) if normalise_ref(was) != normalise_ref(now)]
    named, used = po_references(Invoice(**old)), list(dict.fromkeys(chosen))
    if {normalise_ref(n) for n in named} - {normalise_ref(n) for n in used}:
        changes.append({"field": "po_references", "from": ", ".join(named), "to": ", ".join(used)})
    return changes, {"po_number": chosen[0], "additional_po_numbers": [], "line_items": [
        {**item, "po_number": number} for item, number in zip(old["line_items"], chosen)]}
