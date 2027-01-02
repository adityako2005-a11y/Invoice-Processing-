"""The email that tells a supplier what is wrong with their invoice. No Streamlit here, and nothing is sent.

It is filled in from the failed checks, never written by a model, so it cannot state a figure the decision did not use.
"""

from urllib.parse import quote, urlencode

from apkit.followup import subject_code
from apkit.matching import normalise_ref
from apkit.models import Invoice
from apkit.rules import gst_charged

from . import discrepancies
from .components import separate
from .insight import field
from .text import day, money, regroup

# Failures after which an email to the supplier, or to whoever sent the file, could play into a fraud.
_DO_NOT_WRITE = {
    "bank_details": "the bank account does not match the supplier's record",
    "document_instructions": "the document contains text aimed at an AI",
    "vendor_identity": "the supplier could not be identified",
    "vendor_status": "the supplier is not approved",
    "correction": "the corrected invoice is not what was asked for",
}
_COMPARED = ("line_match", "goods_receipt", "extra_charges", "po_tax", "amount")
_AS_RECORDED = ("po_status", "po_validity", "currency", "credit_match", "credit_amount", "credit_lines",
                "line_arithmetic", "subtotal", "total")


def withheld(result: dict) -> str | None:
    """Why no draft is offered although something failed, or None."""
    reasons = [why for name, why in _DO_NOT_WRITE.items()
               if any(c["name"] == name and c["status"] == "failed" for c in result["checks"])]
    return " and ".join(reasons) or None


def _compared(finding: str, result: dict, currency: str | None) -> str:
    """One finding as a sentence for the supplier."""
    rows, _ = discrepancies.compare([finding], result)
    if not rows:
        if "bundles its items" in finding:
            return "The invoice shows one combined line. Please send an itemised invoice with each item, quantity and unit price."
        return regroup(finding.split("; handle it")[0].rstrip(".") + ".", currency)
    row = rows[0]
    order = finding.split(": ", 1)[0] if finding.startswith("PO-") else ""
    on = f" ({order})" if order else ""
    if row.kind == "amount":
        return (f"{row.label}, including this invoice, comes to {money(row.invoice, currency)}. The purchase order is for "
                f"{money(row.expected, currency)}, a difference of {money(row.excess, currency)}.")
    if row.kind == "price":
        item = f" ({row.note})" if row.note else ""
        return (f"Line {row.item}{item}{on}: the unit price billed is {money(row.invoice, currency)}, against "
                f"{money(row.expected, currency)} on our purchase order (+{row.percent:.1f}%).")
    if row.kind == "quantity":
        what = "received by us" if row.note.endswith("received") else "ordered"
        return f"{row.item}: {row.invoice:g} billed to date, but only {row.expected:g} {what}."
    if row.kind == "tax":
        return (f"Tax{on}: the invoice shows {money(row.invoice, currency)}. At the rate on our purchase order "
                f"it would be {money(row.expected, currency)}.")
    return f"Freight or other charges of {money(row.invoice, currency)}{on} are not on our purchase order."


def _points(result: dict) -> list[str]:
    currency = field(result, "currency")
    failed = [c for c in result["checks"] if c["status"] == "failed"]
    names = {c["name"] for c in failed}
    if "duplicate" in names:  # the other failures are mostly its side effects
        return ["Our records show that we have already received this invoice. Please confirm whether it was sent again "
                "by mistake. If it is a separate charge, send it with a new invoice number and say what it covers."]
    points = []
    if names & {"po_match", "po_reference"}:
        quoted = field(result, "po_number")
        points.append("Please confirm the purchase order number this relates to."
                      + (f" It quotes {quoted}, which we could not match." if quoted and "po_match" in names else ""))
    unread = [item.replace("_", " ") for c in failed if c["name"] in ("mandatory_fields", "legibility")
              for item in c["detail"].partition(": ")[2].rstrip(".").split(", ") if item]
    if unread:
        points.append(f"We could not read or find: {', '.join(dict.fromkeys(unread))}. Please send a clear and complete copy.")
    for check in failed:
        name = check["name"]
        if name in _COMPARED:
            points += [_compared(part, result, currency) for part in separate(check["detail"])]
        elif name in _AS_RECORDED:
            points += [regroup(part.rstrip(".") + ".", currency) for part in separate(check["detail"])]
        elif name == "invoice_date":
            points.append(f"Please check the invoice date. {check['detail'].rstrip('.')}.")
        elif name == "vendor_tax_id":
            points += _tax_id(result, currency)
    return list(dict.fromkeys(points))


def _tax_id(result: dict, currency: str | None) -> list[str]:
    """What to ask the supplier about its GSTIN. Nothing when the fault is in our own vendor record."""
    invoice = Invoice(**result["invoice"])
    if "vendor_tax_id" in invoice.unreadable_fields:
        return []  # asked for with the other values that could not be read
    charged, amount = gst_charged(invoice)
    gst = f"GST of {money(float(amount), currency)}" if amount else "GST"
    if normalise_ref(invoice.vendor_tax_id):
        return [f"{gst} is charged, but our records show you are registered under the composition scheme, which does not "
                "allow GST to be charged. Please send a bill of supply without GST, or tell us if your registration has "
                "changed."] if charged else []
    if charged:
        return [f"{gst} is charged, but your GSTIN is not printed on the invoice. Please send a corrected tax invoice "
                "that shows your GSTIN."]
    return ["Your GSTIN is not printed on the invoice, and no GST is charged. Please confirm whether you are registered "
            "for GST. If you are, please send a corrected invoice that shows your GSTIN."]


def draft(result: dict) -> tuple[str, str] | None:
    """(subject, message) for an invoice that is held or rejected, or None if there is nothing to tell the supplier."""
    if result["status"] not in ("pending_review", "rejected") or not result["invoice"] or withheld(result):
        return None
    points = _points(result)
    if not points:  # held for our own reasons, such as the approval limit
        return None
    kind = "credit note" if field(result, "document_type") == "credit_note" else "invoice"
    number = field(result, "invoice_number")
    name = f"{kind} {number}" if number else f"your {kind}"
    dated = f" dated {day(field(result, 'invoice_date'))}" if field(result, "invoice_date") else ""
    total = money(field(result, "total_amount"), field(result, "currency"))
    outcome = (f"We are unable to accept this {kind} as it stands, for the following reason"
               if result["status"] == "rejected" else f"We have put this {kind} on hold while we check the following point")
    ending = "" if len(points) == 1 else "s"
    body = "\n".join([
        f"Dear {field(result, 'vendor_name') or 'Sir or Madam'},",
        "",
        f"This is about {name}{dated}" + (f" for {total}." if total else "."),
        "",
        f"{outcome}{ending}:",
        "",
        *[f"{n}. {point}" for n, point in enumerate(points, 1)],
        "",
        f"Please reply with a corrected {kind} or an explanation.",
        "",
        "Kind regards,",
        "Accounts Payable",
    ])
    return f"Query on {name} {subject_code(result['run_id'])}", body


def gmail_link(to: str, subject: str, body: str, account: str = "") -> str:
    """Opens Gmail with the message filled in, in `account` if the browser is signed in to it. It is sent only if the
    person presses Send there."""
    return "https://mail.google.com/mail/?" + urlencode({**({"authuser": account} if account else {}), "view": "cm", "fs": 1,
                                                         "to": to, "su": subject, "body": body}, quote_via=quote)


def mail_link(to: str, subject: str, body: str) -> str:
    """The same for whichever email program the computer uses."""
    return f"mailto:{quote(to, safe='@')}?" + urlencode({"subject": subject, "body": body}, quote_via=quote)
