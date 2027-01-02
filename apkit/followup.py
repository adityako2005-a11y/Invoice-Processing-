"""A corrected invoice takes the place of the one that was held, whether or not the supplier was asked for it here.

The correction goes through every check like any other invoice. It is also compared with the version it replaces: a
change that was not asked for always goes to a person, because a genuine email conversation can be taken over by someone else.
"""

import re
from datetime import datetime, timezone

from . import storage
from .database import Database, locked
from .matching import find_line, normalise_ref, normalise_unit, po_references
from .models import Check, Invoice, LineItem, PurchaseOrder
from .policy import MANDATORY_FIELDS, NEXT_ACTION, ROUNDING_TOLERANCE, Status

_CODE = re.compile(r"\[Ref (\d{4}-\d{4,})\]")
_ADDRESS = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>.]+")
ANY = {"unit_price", "quantity", "unit"}


class RequestError(Exception):
    """The request was not saved. The message says why."""


def subject_code(run_id: str) -> str:
    """Goes in the subject of the email, so a reply can be recognised even if its invoice number is different."""
    return f"[Ref {run_id.removeprefix('RUN-')}]"


# --- Asking ---


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _save(run_id: str, change, db: Database) -> dict:
    with locked(db) as ledger:
        run = next((r for r in storage.read(ledger) if r["run_id"] == run_id), None)
        if not run or run["status"] != Status.PENDING_REVIEW:
            raise RequestError("This invoice is no longer pending review.")
        change(run)
        storage.write(ledger, int(run_id.rsplit("-", 1)[1]), run)
    return run


def ask(run_id: str, to: str, db: Database) -> dict:
    """Records that the supplier was emailed. Nothing is sent from here."""
    addresses = [a for a in re.split(r"[,;\s]+", to.lower()) if a]
    if not addresses or not all(_ADDRESS.fullmatch(a) for a in addresses):
        raise RequestError("Enter the email address you wrote to. Only a reply from that address is accepted automatically.")
    return _save(run_id, lambda run: run.update(request={"to": addresses, "sent_at": _now()}), db)


def withdraw(run_id: str, db: Database) -> dict:
    return _save(run_id, lambda run: run.update(request=None), db)


def waiting(run: dict) -> bool:
    return run["status"] == Status.PENDING_REVIEW and bool(run.get("request"))


# --- Recognising the reply ---


def find(invoice: Invoice, key: str, file_hash: str, history: list[dict], source: dict | None) -> dict | None:
    """What to keep in the new run when it corrects an earlier invoice: which one, and what is different.

    Without a request on record, it must put right something that was found wrong. Otherwise it is an ordinary duplicate.
    """
    if invoice.document_type != "invoice":
        return None
    earlier = [r for r in history if r.get("invoice") and r.get("vendor_key") == key and r["file_hash"] != file_hash
               and r["invoice"]["document_type"] == "invoice"]
    asked = [r for r in earlier if waiting(r)]
    number, code = normalise_ref(invoice.invoice_number), _CODE.search((source or {}).get("subject") or "")
    original = next((r for r in asked if number and normalise_ref(r["invoice"]["invoice_number"]) == number), None) or next(
        (r for r in asked if code and r["run_id"] == f"RUN-{code[1]}"), None)
    if original:  # a plain copy is an ordinary duplicate
        return {"of": original["run_id"], "requested": True, "changes": []} if compare(original, invoice) else None
    for status in (Status.PENDING_REVIEW, Status.REJECTED):
        for run in sorted((r for r in earlier if r["status"] == status), key=lambda r: r["run_id"], reverse=True):
            repeats = any(c["name"] == "duplicate" and c["status"] == "failed" for c in run["checks"])
            if (number and not repeats and normalise_ref(run["invoice"]["invoice_number"]) == number
                    and any(c["asked"] for c in compare(run, invoice))):
                return {"of": run["run_id"], "requested": False, "changes": []}
    return None


def original_of(run: dict, history: list[dict]) -> dict | None:
    """The version this run corrects, unless that one was approved or replaced by another."""
    link = run.get("correction")
    found = link and next((r for r in history if r["run_id"] == link["of"]), None)
    return found if found and (found["status"] in (Status.PENDING_REVIEW, Status.REJECTED) or found.get("replaced_by") == run["run_id"]) else None


def check(run: dict, original: dict, invoice: Invoice) -> Check:
    """Whether only what was wrong has changed, and it came from where the request went, or the earlier version came from."""
    requested = run["correction"].get("requested", True)
    changes = run["correction"]["changes"] = compare(original, invoice)
    extra = list(dict.fromkeys(c["field"] for c in changes if c["asked"] is False))
    sender, asked = (run.get("email") or {}).get("sender"), (original.get("request") or {}).get("to") or []
    known = asked if requested else [s for s in [(original.get("email") or {}).get("sender")] if s]
    problems = []
    if extra:
        names = ", ".join(name[0].lower() + name[1:] for name in extra)
        problems.append(f"The corrected invoice also changes something that was not {'asked for' if requested else 'among the problems found'}: {names}.")
    if run.get("email") and sender not in known and (requested or known):  # an upload by hand leaves nothing to compare with
        problems.append(f"The {'reply' if requested else 'corrected invoice'} came from {sender or 'an unknown sender'}, but the "
                        f"{'request went to' if requested else 'earlier version came from'} {', '.join(known)}.")
    if problems:
        return Check(name="correction", status="failed",
                     detail=" ".join(problems) + " Confirm it with the supplier by phone, using a number you already have.")
    return Check(name="correction", status="passed", detail=f"Only what was {'asked for' if requested else 'found wrong'} has changed since the earlier version.")


def replace(original: dict, run: dict) -> dict:
    """The original, now settled. Its checks and reasons stay on record."""
    return {**original, "before": {k: original[k] for k in ("status", "message")}, "status": Status.REPLACED.value,
            "message": "Replaced by a corrected invoice from the supplier.", "next_action": NEXT_ACTION[Status.REPLACED],
            "replaced_by": run["run_id"], "replaced_at": _now()}


# --- What changed ---


def _asked_for(original: dict, old: Invoice) -> tuple[dict[int, set], set[int], bool, set[str]]:
    """What the failed checks question: values by line (from 0), lines that may go, whether any line may change, and
    the names of the failed checks."""
    failed = {c["name"] for c in original["checks"] if c["status"] == "failed"}
    every = [d for c in original["checks"] if c["status"] == "failed" and c["name"] in ("line_match", "goods_receipt", "line_arithmetic")
             for d in c["detail"].split("; ")]
    values, removable, anything = {}, set(), False
    orders = {p["purchase_order"]["po_number"]: PurchaseOrder(**p["purchase_order"])
              for p in original.get("allocations") or ([original] if original.get("purchase_order") else [])}

    def codes(item: LineItem) -> set[str]:
        lines = (find_line(item, order) for order in orders.values())
        return {normalise_ref(item.product_code), *(normalise_ref(line.product_code) for line in lines if line)}

    for text in every:
        if "bundles its items" in text:
            anything = True
        elif billed := re.match(r"(?:[^\s:]+: )?([^:]+): [\d.]+ billed to date", text):
            for i, item in enumerate(old.line_items):
                if normalise_ref(billed[1]) in codes(item):
                    values.setdefault(i, set()).add("quantity")
        elif line := re.match(r"(?:[^\s:]+: )?[Ll]ine (\d+)\b", text):
            i = int(line[1]) - 1
            values.setdefault(i, set()).update({"unit_price"} if "above the PO price" in text else ANY)
            if text.rstrip(".").endswith("is not on the PO") or "credit or zero line" in text:
                removable.add(i)
    if "amount" in failed and not values and not anything and not failed & {"extra_charges", "po_tax"}:  # over the order as a whole, with no line to blame
        values = {i: {"unit_price", "quantity"} for i in range(len(old.line_items))}
    return values, removable, anything, failed


def _same_item(a: LineItem, b: LineItem) -> bool:
    one, two = normalise_ref(a.product_code), normalise_ref(b.product_code)
    if one and two:
        return one == two
    return " ".join((a.description or "").lower().split()) == " ".join((b.description or "").lower().split())


def _close(a, b, by: float = 0.005) -> bool:
    return a == b or (a is not None and b is not None and abs(a - b) <= by)


def compare(original: dict, new: Invoice) -> list[dict]:
    """Every difference that matters. `asked` is True for a fix that was asked for, None for a figure or date that
    simply follows from a new version, and False for anything else."""
    old = Invoice(**original["invoice"])
    values, removable, anything, failed = _asked_for(original, old)
    unclear, changes = set(old.unreadable_fields), []

    def note(label: str, was, now, asked, kind: str = "text") -> None:
        changes.append({"field": label, "from": was, "to": now, "asked": asked, "kind": kind})

    def filled(name: str) -> bool:
        """It was missing or could not be read, which the supplier was asked to put right."""
        return name in unclear or (name in MANDATORY_FIELDS and getattr(old, name) in (None, "", []))

    if normalise_ref(old.invoice_number) != normalise_ref(new.invoice_number):
        note("Invoice number", old.invoice_number, new.invoice_number, filled("invoice_number"))
    for name, label in (("invoice_date", "Invoice date"), ("due_date", "Due date")):
        if getattr(old, name) != getattr(new, name):
            note(label, getattr(old, name), getattr(new, name), True if "invoice_date" in failed or filled(name) else None, "date")
    if normalise_ref(old.vendor_tax_id) != normalise_ref(new.vendor_tax_id):
        note("Supplier tax ID", old.vendor_tax_id, new.vendor_tax_id, "vendor_tax_id" in failed or filled("vendor_tax_id"))
    accounts = [sorted({normalise_ref(a) for a in found.bank_accounts} - {""}) for found in (old, new)]
    if accounts[0] != accounts[1]:
        note("Bank account", ", ".join(old.bank_accounts) or None, ", ".join(new.bank_accounts) or None, False)
    if old.currency != new.currency:
        note("Currency", old.currency, new.currency, "currency" in failed or filled("currency"))
    order_asked = bool(failed & {"po_match", "po_reference", "po_status", "po_validity"})
    named = [po_references(found) for found in (old, new)]
    if {normalise_ref(n) for n in named[0]} != {normalise_ref(n) for n in named[1]}:
        note("Purchase order", ", ".join(named[0]) or None, ", ".join(named[1]) or None, order_asked)
    if bool(old.prices_include_tax) != bool(new.prices_include_tax):
        note("Prices include tax", "Yes" if old.prices_include_tax else "No", "Yes" if new.prices_include_tax else "No", False)

    left = list(enumerate(new.line_items))
    for i, item in enumerate(old.line_items):
        label = f"line {i + 1}"
        found = next((pair for pair in left if _same_item(item, pair[1])), None)
        if not found:
            note(f"Item removed, {label}", item.description or item.product_code, None, anything or i in removable)
            continue
        left.remove(found)
        now, asked = found[1], ANY if anything else values.get(i, set())
        for name, title in (("quantity", "Quantity"), ("unit_price", "Unit price")):
            was, value = getattr(item, name), getattr(now, name)
            if not _close(was, value):
                note(f"{title}, {label}", was, value, name in asked or was is None, "money" if name == "unit_price" else "number")
        if item.unit and now.unit and normalise_unit(item.unit) != normalise_unit(now.unit):
            note(f"Unit, {label}", item.unit, now.unit, "unit" in asked)
        if item.po_number and now.po_number and normalise_ref(item.po_number) != normalise_ref(now.po_number):
            note(f"Purchase order, {label}", item.po_number, now.po_number, order_asked)
    for i, item in left:
        note(f"Item added, line {i + 1}", None, item.description or item.product_code, anything or not old.line_items)

    for name, label, asked in (("discount", "Discount", False), ("freight", "Freight", "extra_charges" in failed),
                               ("other_charges", "Other charges", "extra_charges" in failed)):
        if not _close(getattr(old, name) or 0, getattr(new, name) or 0):
            note(label, getattr(old, name), getattr(new, name), asked or filled(name), "money")
    rates = [sum(t.rate_percent or 0 for t in found.tax_lines) for found in (old, new)]
    if not _close(*rates):
        note("Tax rate (%)", rates[0], rates[1], bool(failed & {"po_tax", "tax", "vendor_tax_id"}), "number")
    taxes = [None if None in (found := [t.amount for t in v.tax_lines]) else sum(found) for v in (old, new)]
    for label, was, now in (("Subtotal", old.subtotal, new.subtotal), ("Tax", *taxes), ("Invoice total", old.total_amount, new.total_amount)):
        if not _close(was, now, float(ROUNDING_TOLERANCE)):
            note(label, was, now, None, "money")
    return changes
