"""Figures worked out from saved runs and purchase orders. No Streamlit here, so it is easy to test."""

import re
from collections import Counter
from datetime import date, timedelta
from typing import NamedTuple

from apkit.models import PurchaseOrder
from apkit.rules import allocated, billed_amounts

LABELS = {"approved": "Approved", "pending_review": "Pending review", "rejected": "Rejected",
          "replaced": "Replaced", "processing_error": "Could not process"}

# Every check, under the stage of the workflow it belongs to, in the order they run.
STAGES = {
    "Duplicate detection": {"duplicate": "Duplicate check"},
    "Data validation": {
        "correction": "Changes in the corrected invoice", "mandatory_fields": "Required fields", "legibility": "Legibility", "single_invoice": "Single invoice",
        "invoice_date": "Invoice date", "line_arithmetic": "Line totals", "subtotal": "Subtotal",
        "total": "Invoice total", "tax": "Tax calculation", "document_instructions": "Text aimed at an AI",
        "vendor_identity": "Supplier identity", "vendor_status": "Supplier status",
        "vendor_tax_id": "Supplier tax ID", "bank_details": "Bank details",
    },
    "Purchase order matching": {
        "po_match": "PO match", "po_status": "PO status", "po_validity": "PO dates", "currency": "Currency",
        "credit_match": "Credited invoice", "po_reference": "PO number given",
    },
    "Financial verification": {
        "line_match": "Items, prices and quantities", "extra_charges": "Extra charges", "po_tax": "Tax against PO",
        "amount": "Amount against PO", "goods_receipt": "Goods received", "credit_lines": "Credited items and prices",
        "credit_amount": "Credit against invoice", "approval_limit": "Approval limit",
    },
}
NAMES = {name: label for group in STAGES.values() for name, label in group.items()}

EXCEPTIONS = {
    "Duplicate invoice": {"duplicate"},
    "Amount discrepancy": {"amount", "line_match", "extra_charges", "po_tax", "line_arithmetic", "subtotal", "total", "tax",
                           "goods_receipt", "credit_lines", "credit_amount"},
    "Vendor problem": {"vendor_identity", "vendor_status", "vendor_tax_id", "bank_details"},
    "PO mismatch": {"po_match", "po_status", "po_validity", "currency", "credit_match", "po_reference"},
    "Missing or unclear data": {"mandatory_fields", "legibility", "single_invoice", "invoice_date"},
    "Suspicious document": {"document_instructions"},
    "Above approval limit": {"approval_limit"},
    "Unexpected change": {"correction"},
}
NOT_AN_INVOICE = "Not an invoice"
UNREADABLE = "File or service error"

def check_name(name: str) -> str:
    return NAMES.get(name, name.replace("_", " ").capitalize())


def field(run: dict, name: str):
    return (run["invoice"] or {}).get(name)


def amount(run: dict) -> float | None:
    """The document's total. A credit note counts as negative, however it was printed."""
    total = field(run, "total_amount")
    return -abs(total) if total is not None and field(run, "document_type") == "credit_note" else total


def matched(run: dict) -> str | None:
    """The PO or POs a run was matched to."""
    return ", ".join(number for number, *_ in allocated(run)) or None


def amount_on(run: dict, po_number: str) -> float | None:
    """The part of an invoice that belongs to one PO. None while it is still in another currency."""
    orders = [a["purchase_order"] for a in run.get("allocations") or []] or [run.get("purchase_order")]
    if not run.get("exchange_rate") and any(o and o["po_number"] == po_number and o["currency"] != field(run, "currency")
                                            for o in orders):
        return None
    return next((amount for number, amount, _ in allocated(run) if number == po_number), None)


def vendor(run: dict) -> str:
    return field(run, "vendor_name") or "Unknown"


def failed(run: dict) -> list[str]:
    """Names of the checks that stopped a run, as the system found them, even if a reviewer decided it later."""
    checks = run["review"]["system_decision"]["checks"] if run.get("review") else run["checks"]
    return [c["name"] for c in checks if c["status"] == "failed"]


def corrects(run: dict) -> bool:
    """Whether it is a corrected version of an earlier invoice, and not a repeat of one."""
    return bool(run.get("correction")) and not duplicate_of(run)


def duplicate_of(run: dict) -> str | None:
    """The run that this one repeats, if it was flagged as a duplicate."""
    detail = next((c["detail"] for c in run["checks"] if c["name"] == "duplicate" and c["status"] == "failed"), "")
    found = re.search(r"RUN-\d+-\d+", detail)
    return found[0] if found else None


def exceptions(run: dict) -> list[str]:
    """Kinds of problem in a run. Empty if it went straight through."""
    if run["status"] == "processing_error":
        return [UNREADABLE]
    if run["invoice"] and run["invoice"]["document_type"] != "invoice" and not run["checks"]:
        return [NOT_AN_INVOICE]
    # A duplicate also overruns its PO, for example, but only the failure that rejected it is the reason. Being a
    # duplicate is always shown.
    names = {c["name"] for c in run["checks"] if c["status"] == "failed" and c["rejects"]} or set(failed(run))
    names |= {"duplicate"} & set(failed(run))
    return [kind for kind, checks in EXCEPTIONS.items() if names & checks]


# What the Invoices page can be narrowed to, and what each one means.
CATEGORIES = {
    "All": ("Every invoice received.", lambda r: True),
    "Processed": ("Settled: approved, rejected or replaced by a corrected version.", lambda r: r["status"] in ("approved", "rejected", "replaced")),
    "Under review": ("Waiting for a person to decide.", lambda r: r["status"] == "pending_review"),
    "Approved": ("Passed the checks, or cleared by a reviewer. Nothing has been paid.", lambda r: r["status"] == "approved"),
    "Rejected": ("Turned down by the rules or by a reviewer.", lambda r: r["status"] == "rejected"),
    "Duplicates": ("Flagged as a repeat of an earlier invoice, whatever was decided.", lambda r: "duplicate" in failed(r)),
    "Not read": ("The file or the service had a problem, so there is no decision.", lambda r: r["status"] == "processing_error"),
}


def waiting(history: list[dict]) -> list[dict]:
    return [r for r in history if r["status"] == "pending_review"]


class Due(NamedTuple):
    on: date
    printed: bool  # otherwise worked out from the company's payment terms


OVERDUE, SOON, LATER, UNDATED = DUE_GROUPS = ("Overdue", "Due in 7 days", "Due later", "No due date")
SOON_DAYS = 7


def _date(iso: str | None) -> date | None:
    try:
        return date.fromisoformat(iso) if iso else None
    except ValueError:
        return None


def due(run: dict, terms: int) -> Due | None:
    """When an invoice has to be paid. `terms` is the days allowed when it prints no due date; 0 means do not work one out."""
    if field(run, "document_type") != "invoice":  # a credit note is not paid
        return None
    if printed := _date(field(run, "due_date")):
        return Due(printed, True)
    issued = _date(field(run, "invoice_date"))
    return Due(issued + timedelta(days=terms), False) if issued and terms else None


def due_group(found: Due | None, today: date) -> str:
    if not found:
        return UNDATED
    days = (found.on - today).days
    return OVERDUE if days < 0 else SOON if days <= SOON_DAYS else LATER


def due_order(run: dict, terms: int) -> tuple:
    """Sorts the most urgent first. Undated ones come last, and then whichever has waited longest."""
    found = due(run, terms)
    return (found.on if found else date.max, run["uploaded_at"], run["run_id"])


def waiting_by_due(history: list[dict], terms: int, today: date) -> list[dict]:
    """How many waiting invoices are in each group, and their value by currency."""
    groups = {name: {"name": name, "count": 0, "values": Counter()} for name in DUE_GROUPS}
    for run in waiting(history):
        row = groups[due_group(due(run, terms), today)]
        row["count"] += 1
        if amount(run) is not None:
            row["values"][field(run, "currency") or ""] += amount(run)
    return list(groups.values())


def waiting_by_vendor(history: list[dict]) -> list[dict]:
    """Invoices under review for each vendor: the most first, then whoever has waited longest."""
    found: dict[str, dict] = {}
    for run in waiting(history):
        row = found.setdefault(vendor(run), {"vendor": vendor(run), "count": 0, "values": Counter(), "since": run["uploaded_at"]})
        row["count"] += 1
        row["since"] = min(row["since"], run["uploaded_at"])
        if amount(run) is not None:
            row["values"][field(run, "currency") or ""] += amount(run)
    return sorted(found.values(), key=lambda row: (-row["count"], row["since"], row["vendor"].lower()))


def went_to_review(run: dict) -> bool:
    return run["status"] in ("pending_review", "replaced") or bool(run.get("review"))


def efficiency(history: list[dict]) -> dict:
    """Shares are of every run. Times cover only the runs that recorded one."""
    if not history:
        return {"automation": None, "review": None, "extraction": None, "seconds": None, "timed": 0}
    count = len(history)
    automatic = sum(r["status"] in ("approved", "rejected") and not r.get("review") for r in history)
    times = [r["duration_seconds"] for r in history
             if r["invoice"] and r.get("duration_seconds") is not None]
    return {
        "automation": automatic / count,
        "review": sum(map(went_to_review, history)) / count,
        "extraction": sum(bool(r["invoice"]) for r in history) / count,
        "seconds": sum(times) / len(times) if times else None,
        "timed": len(times),
    }


def flow(history: list[dict]) -> dict[str, int]:
    """How many invoices each part of the process handled: the AI, the rules and people."""
    return {
        "received": len(history), "email": sum(bool(r.get("email")) for r in history),
        "read": sum(bool(r["invoice"]) for r in history),
        "rules": sum(r["status"] in ("approved", "rejected") and not r.get("review") for r in history),
        "person": sum(map(went_to_review, history)), "open": len(waiting(history)),
    }


def exception_counts(history: list[dict]) -> list[tuple[str, int]]:
    return Counter(kind for r in history for kind in exceptions(r)).most_common()


def trend(history: list[dict], weekly: bool, least: int = 1) -> list[dict]:
    """Runs per day, or per week starting Monday, with quiet periods kept as zero. Covers at least `least` periods."""
    def period(iso: str) -> date:
        when = date.fromisoformat(iso[:10])
        return when - timedelta(days=when.weekday()) if weekly else when

    counts = Counter((period(r["uploaded_at"]), r["status"]) for r in history)
    if not counts:
        return []
    start, end = min(d for d, _ in counts), max(d for d, _ in counts)
    step = timedelta(days=7 if weekly else 1)
    start = min(start, end - step * (least - 1))
    days = [start + step * i for i in range((end - start) // step + 1)]
    return [{"Period": d.isoformat(), "Outcome": label, "Invoices": counts[d, status]}
            for d in days for status, label in LABELS.items()]


def usage(order: PurchaseOrder, history: list[dict]) -> dict:
    """How much of a PO is used. Only approved invoices count, exactly as in the approval rules."""
    billed = float(billed_amounts([order], history)[order.po_number])
    runs = [r for r in history if order.po_number in (number for number, *_ in allocated(r))]
    held = sum(amount_on(r, order.po_number) or 0 for r in waiting(runs))
    return {
        "opening": order.previously_invoiced_amount, "approved": billed - order.previously_invoiced_amount,
        "billed": billed, "remaining": max(order.total - billed, 0), "held": held,
        "share": billed / order.total if order.total else 0, "runs": runs,
    }
