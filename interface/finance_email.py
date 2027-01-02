"""The text of the daily email to the finance team. Filled in from the records, never written by a model. No Streamlit here."""

from collections import Counter
from datetime import datetime
from html import escape

from apkit.finance import INDIA
from apkit.policy import Status

from .insight import NAMES, amount, due, field, matched, vendor
from .text import day, due_in, money

SAFETY = ("Pay only to the bank account in your own supplier records. This email never gives or changes bank details. If a message "
          "asks you to use another account, phone the supplier on a number you already have.")
ONCE = "Each invoice is listed in one daily email only. If you see one again, do not pay it twice."
_HEADINGS = ("Supplier", "Invoice", "Purchase order", "Invoice date", "Payment due", "Amount", "Approved by", "Note")


def _short(text, limit: int = 60) -> str:
    """Text read from a document, on one line and not too long."""
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _note(run: dict) -> str:
    notes = []
    if field(run, "document_type") == "credit_note":
        credited = ", ".join(field(run, "credited_invoice_numbers") or [])
        notes.append("Credit note: deduct it" + (f" (invoice {_short(credited)})" if credited else ""))
    accepted = (run.get("review") or {}).get("overridden_checks") or []
    if "bank_details" in accepted:
        notes.append("The bank account on this invoice is not the one on record. Phone the supplier before paying")
    if others := [NAMES.get(n, n.replace("_", " ")).lower() for n in accepted if n != "bank_details"]:
        notes.append(f"Approved despite: {', '.join(others)}")
    return ". ".join(notes)


def rows(runs: list[dict], terms: int, now: datetime) -> list[tuple[str, ...]]:
    """The most urgent first, credit notes last."""
    today, found = now.astimezone(INDIA).date(), []
    for run in runs:
        when, by = due(run, terms), (run.get("review") or {}).get("reviewer")
        shown = "–"
        if when:
            near = (when.on - today).days <= 7
            shown = f"{day(when.on.isoformat())}{f' ({due_in(when.on, today).lower()})' if near else ''}{'' if when.printed else ', estimated'}"
        found.append(((when is None, when.on if when else today), (
            _short(vendor(run)), _short(field(run, "invoice_number") or "None"), _short(matched(run) or "None"), day(field(run, "invoice_date")) or "–",
            shown, money(amount(run), field(run, "currency")) or "–", _short(by) if by else "All checks passed", _note(run))))
    return [row for _, row in sorted(found, key=lambda item: item[0])]


def totals(runs: list[dict]) -> str:
    """By currency, after credit notes."""
    sums = Counter()
    for run in runs:
        sums[field(run, "currency")] += amount(run) or 0
    return " + ".join(money(value, currency) for currency, value in sums.items())


def write(runs: list[dict], terms: int, now: datetime) -> tuple[str, str, str]:
    """(subject, plain text, HTML)."""
    assert all(r["status"] == Status.APPROVED for r in runs)
    date = f"{now.astimezone(INDIA):%d %b %Y}"
    credits = any(field(r, "document_type") == "credit_note" for r in runs)
    count = f"{len(runs)} {'document' if credits else 'invoice'}{'' if len(runs) == 1 else 's'} approved"
    if not runs:
        text = f"No invoices were approved since the last daily email. Nothing needs to be paid from this one ({date})."
        return f"No invoices approved, {date}", text, f"<p>{text}</p>"
    table = rows(runs, terms, now)
    total = f"Total{' after credit notes' if credits else ''}: {totals(runs)}"
    intro = "These were approved since the last daily email and are ready for payment. Nothing has been paid."
    text = "\n".join([f"{count}, {date}", total, "", intro, ""] + [
        line for n, row in enumerate(table, 1) for line in (
            f"{n}. {row[0]}, {row[1]}: {row[5]}", *(f"   {name}: {value}" for name, value in zip(_HEADINGS, row)
                                                    if value and name not in ("Supplier", "Invoice", "Amount")), "")] + [SAFETY, "", ONCE])
    cell = "padding:8px 10px;border-bottom:1px solid #dfe5e2;text-align:{};vertical-align:top"
    side = ["right" if name == "Amount" else "left" for name in _HEADINGS]
    head = "".join(f'<th style="{cell.format(s)};background:#eef4f1;font-size:12px">{name}</th>' for name, s in zip(_HEADINGS, side))
    body = "".join("<tr>" + "".join(f'<td style="{cell.format(s)}{";white-space:nowrap" if s == "right" else ""}">{escape(value)}</td>'
                                    for value, s in zip(row, side)) + "</tr>" for row in table)
    page = (f'<div style="font-family:Arial,sans-serif;font-size:14px;color:#1c2733"><h2 style="font-size:18px;margin:0 0 4px">{count}, {date}</h2>'
            f'<p style="margin:0 0 12px"><b>{escape(total)}</b></p><p>{intro}</p>'
            f'<table style="border-collapse:collapse;font-size:13px;width:100%"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'
            f'<p style="margin-top:16px;padding:10px 12px;background:#fdf3e1;border-left:4px solid #d99a2b"><b>Before you pay:</b> {SAFETY}</p>'
            f'<p style="color:#5b6770;font-size:12px">{ONCE}</p></div>')
    return f"{count} for payment, {date}", text, page
