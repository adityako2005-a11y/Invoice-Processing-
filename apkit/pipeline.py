"""Run one invoice through every stage, decide, and record the outcome."""

import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import followup, refdata, settings, storage
from .credit import credit_checks, unsigned
from .database import Database, Error as DatabaseError, locked
from .extraction import ExtractionError, extract_invoice
from .intake import FileRejected, inspect_pdf, split_pdf
from .matching import allocate, find_line, identify_vendor, in_po_units, match_po, normalise_ref, po_references
from .models import Check, Invoice, PurchaseOrder
from .policy import NEXT_ACTION, Status
from .rules import (billed_amounts, company_checks, convert, duplicate_check, multi_po_checks, po_checks, split_freight, split_total,
                    supplier_detail_checks, tax_id_check, vendor_key, vendor_status_check)
from .validation import validate


def decide(checks: list[Check]) -> tuple[Status, str]:
    """Any rejecting failure rejects; any other failure needs a person; otherwise approve."""
    failed = [c for c in checks if c.status == "failed"]
    # An invoice whose own total could not be verified must not be approved.
    unverified = [c for c in checks if c.name == "total" and c.status == "not_checked"]
    rejecting = [c for c in failed if c.rejects]
    if rejecting:
        return Status.REJECTED, " ".join(c.detail for c in rejecting)
    if failed or unverified:
        return Status.PENDING_REVIEW, " ".join(c.detail for c in failed + unverified)
    why = [c.detail for name in ("credit_match", "credit_amount", "credit_lines", "po_match", "line_match", "amount") for c in checks if c.name == name]
    return Status.APPROVED, " ".join(["All checks passed.", *why, "Nothing has been paid."])


def process(filename: str, content: bytes, extract=extract_invoice, db: Database = storage.DEFAULT_DB,
            on_stage=lambda stage: None, keep=lambda content: None, separate: bool = True,
            source: dict | None = None) -> dict:
    """`on_stage` is told "extracting" and then "checking" as the work reaches them, for a progress display.

    A file that holds several invoices is separated, and each one gets its own run. The first is returned, with every
    run ID in `split_runs`. `keep` is given the PDF of each separated invoice. `source` is the email it came from.
    """
    started = time.perf_counter()
    file_hash = hashlib.sha256(content).hexdigest()
    seq, run_id = storage.create_run(filename, file_hash, db)
    result = {
        "run_id": run_id, "filename": filename, "file_hash": file_hash,
        "page_count": None, "scanned": None, "invoice": None, "checks": [],
        "vendor_key": None, "matched_po": None, "purchase_order": None, "candidates": [], "billed_lines": [],
        "email": source,  # sender, subject and time received, when it came from the inbox
        "allocations": [],  # one entry per PO, only when the invoice covers several; matched_po is then None
        "billed_amount": None, "exchange_rate": None, "credited_run": None,
        "correction": None,  # the held invoice that this one corrects, and what changed
        "review": None, "billed_before": None, "duration_seconds": None,
    }

    def conclude(status: Status, message: str) -> None:
        result.update(status=status.value, message=message, next_action=NEXT_ACTION[status],
                      duration_seconds=round(time.perf_counter() - started, 2))

    def finish(status: Status, message: str) -> dict:
        conclude(status, message)
        storage.save_result(seq, result, db)
        return result

    try:
        info = inspect_pdf(content)
        result.update(page_count=info.page_count, scanned=info.scanned)
        on_stage("extracting")
        invoice = extract(content)
        if separate and invoice.invoice_count > 1:
            if parts := split_pdf(content, invoice.invoice_start_pages, invoice.invoice_count):
                storage.discard(seq, db)  # the file gets no run of its own, only its invoices do
                return _process_parts(filename, parts, extract, db, on_stage, keep, source)
        if info.instructions:
            seen = " ".join(" ".join(invoice.embedded_instructions).split()).lower()
            found = [text for text in info.instructions if text.lower() not in seen]
            invoice = invoice.model_copy(update={"embedded_instructions": invoice.embedded_instructions + found})
    except (FileRejected, ExtractionError) as error:
        return finish(Status.PROCESSING_ERROR, str(error))

    on_stage("checking")
    result["invoice"] = invoice.model_dump()
    if invoice.document_type not in ("invoice", "credit_note"):
        kind = invoice.document_type.replace("_", " ")
        return finish(Status.REJECTED, f"This is a {kind}, not an invoice. Upload the final invoice.")

    try:
        vendors, orders = refdata.load()
    except (OSError, ValueError) as error:
        return finish(Status.PROCESSING_ERROR, f"Reference data is unavailable: {error}")

    try:
        rules = settings.load(db)
        # Locked, so two copies of one invoice cannot both miss each other.
        with locked(db) as ledger:
            history = storage.read(ledger)
            key = vendor_key(identify_vendor(invoice, vendors)[0], invoice)
            result["correction"] = followup.find(invoice, key, file_hash, history, source)
            checks = run_checks(invoice, file_hash, vendors, orders, history, result, rules=rules)
            conclude(*decide(checks))
            storage.write(ledger, seq, result)
            # Only a correction that changed what was asked for takes over by itself. Otherwise a person decides first.
            if result["status"] != Status.REJECTED and any(c.name == "correction" and c.status == "passed" for c in checks):
                original = followup.original_of(result, history)
                if original["status"] == Status.PENDING_REVIEW:  # a rejected one is settled already, and stays as it is
                    storage.write(ledger, _number(original["run_id"]), followup.replace(original, result))
        return result
    except DatabaseError as error:
        return finish(Status.PROCESSING_ERROR, f"The invoice history is unavailable: {error}")


def _process_parts(filename: str, parts, extract, db: Database, on_stage, keep, source) -> dict:
    """Reads the separated invoices at the same time, then decides them one by one in page order."""
    stem, results = Path(filename).stem, []
    with ThreadPoolExecutor(4) as pool:
        reads = [pool.submit(extract, content) for _, _, content in parts]
        for (first, last, content), read in zip(parts, reads):
            keep(content)
            pages = f"page {first}" if first == last else f"pages {first}-{last}"
            results.append(process(f"{stem} ({pages}).pdf", content, extract=lambda _, read=read: read.result(),
                                   db=db, on_stage=on_stage, separate=False, source=source))
    return {**results[0], "split_runs": [r["run_id"] for r in results]}


def _number(run_id: str) -> int:
    return int(run_id.rsplit("-", 1)[1])


def billed_lines(items, order) -> list[tuple[str, float]]:
    """In the PO's units."""
    return [(line.product_code, float(in_po_units(item, line))) for item in items
            if (line := find_line(item, order)) and item.quantity is not None]


def run_checks(invoice: Invoice, file_hash: str, vendors, orders, history, result: dict,
               exchange_rate: float | None = None, rules: settings.Rules = settings.Rules()) -> list[Check]:
    """Runs every check and stores what was matched, and the checks, in `result`.

    `exchange_rate` comes only from a reviewer: units of the PO's currency for one unit of the invoice's.
    """
    orders = [o.model_copy(update={"tolerance_percent": rules.tolerance_percent}) for o in orders]
    if invoice.document_type == "credit_note":
        invoice = unsigned(invoice)
    vendor, identity = identify_vendor(invoice, vendors)
    key = vendor_key(vendor, invoice)
    result["vendor_key"] = key
    # When an older run is reviewed, a later copy or correction is not a reason to stop it, unless that one was approved.
    later = (Status.REJECTED, Status.PENDING_REVIEW) if result.get("status") == Status.PENDING_REVIEW else (Status.REJECTED,)
    seen = [r for r in history if r["status"] not in later or _number(r["run_id"]) < _number(result["run_id"])]
    original = followup.original_of(result, history)  # the version this one corrects is expected to look like it
    seen = [r for r in seen if not original or r["run_id"] != original["run_id"]]
    # Duplicates come first, so a repeat is the first thing reported. Finding the supplier above only tells whose number it is.
    repeat = duplicate_check(invoice, key, file_hash, seen)
    if original and repeat.status != "failed":
        repeat.detail = (f"Not a duplicate. This is a corrected version of invoice {original['invoice']['invoice_number'] or 'with no number'}, "
                         f"seen in {original['run_id']}.")
        repeat.status = "passed"
    checks = [repeat, *([followup.check(result, original, invoice)] if original else []), *validate(invoice), identity, tax_id_check(invoice, vendor)]
    if vendor:
        checks += [vendor_status_check(vendor), *supplier_detail_checks(invoice, vendor)]
    checks += company_checks(invoice, po_references(invoice), rules)

    def saved() -> list[Check]:
        result["checks"] = [check.model_dump() for check in checks]
        return checks

    result.update(matched_po=None, purchase_order=None, candidates=[], billed_lines=[], billed_before=None, allocations=[],
                  billed_amount=None, exchange_rate=None, credited_run=None)
    if invoice.document_type == "credit_note":
        checks += credit_checks(invoice, key, history, result)
        current = {o.po_number: o for o in orders}
        for part in result["allocations"] or [result]:
            number = part.get("po_number") or part.get("matched_po")
            if number:
                order = current.get(number) or PurchaseOrder(**part["purchase_order"])
                part["billed_before"] = float(billed_amounts([order], history)[number])
        return saved()

    printed, named = invoice.currency, po_references(invoice)
    target = next((o for o in orders if named and normalise_ref(o.po_number) == normalise_ref(named[0])), None)
    if exchange_rate and target and printed and target.currency != printed:
        invoice = convert(invoice, exchange_rate, target.currency)
        result.update(exchange_rate=exchange_rate, billed_amount=invoice.total_amount)

    def finish() -> list[Check]:
        for check in checks:
            if check.name == "currency" and result["exchange_rate"] and check.status == "passed":
                check.detail = (f"The invoice is in {printed}. A reviewer converted it at {exchange_rate:g} {target.currency} "
                                f"for 1 {printed}.")
        return saved()

    if len(po_references(invoice)) > 1:
        parts, match = allocate(invoice, vendor, orders)
        checks.append(match)
        if parts:
            freight = split_freight(invoice, [order for order, _ in parts], history)
            shares = split_total(invoice, parts, freight)
            checks += multi_po_checks(invoice, parts, shares, history)
            result["allocations"] = [{
                "po_number": order.po_number, "amount": share, "lines": lines, "purchase_order": order.model_dump(),
                "billed_before": float(billed_amounts([order], history)[order.po_number]),
                "billed_lines": billed_lines([invoice.line_items[i] for i in lines], order),
                "freight": float(extra),
            } for (order, lines), share, extra in zip(parts, shares, freight)]
        return finish()

    order, match, candidates = match_po(invoice, vendor, orders, billed_amounts(orders, history))
    checks.append(match)
    result["candidates"] = candidates
    if order:
        result.update(matched_po=order.po_number, purchase_order=order.model_dump(),
                      billed_before=float(billed_amounts([order], history)[order.po_number]))
        checks += po_checks(invoice, order, history)
        result["billed_lines"] = billed_lines(invoice.line_items, order)
    return finish()
