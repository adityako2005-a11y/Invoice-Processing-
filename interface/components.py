"""Reusable HTML pieces. Everything that came from a document is escaped here."""

import re
from html import escape

import streamlit as st

from apkit.matching import find_line, in_po_units, net_price, normalise_ref, po_references
from apkit.models import Invoice, LineItem, PurchaseOrder
from apkit.rules import allocated, gst_charged

from . import discrepancies
from .insight import LABELS, STAGES, amount as signed_amount, check_name, duplicate_of, exceptions, matched
from .text import day, money, number, regroup, unnumbered

_MARKS = {"passed": "check", "failed": "x", "warning": "alert", "not_checked": "dash", "skipped": "dash",
          "active": "dash", "waiting": "dash"}
_WORDS = {"passed": "Passed", "failed": "Needs attention", "warning": "Needs a person", "not_checked": "Not checked",
          "skipped": "Not reached", "active": "In progress", "waiting": "Waiting"}

# Checks that put a mark against each headline field.
_FIELD_CHECKS = {
    "Supplier": {"vendor_identity", "vendor_status", "bank_details"}, "Supplier tax ID": {"vendor_tax_id"},
    "Subtotal": {"subtotal"}, "Tax": {"tax", "po_tax"}, "Invoice number": {"duplicate"},
    "Invoice date": {"invoice_date", "po_validity"}, "Invoice total": {"total", "amount", "credit_amount"},
    "Matched PO": {"po_match", "po_status"}, "Credits invoice": {"credit_match"},
}


def icon(name: str) -> str:
    """Drawn by style.css, because st.html removes inline SVG."""
    return f'<span class="ico {name}" aria-hidden="true"></span>'


def _mark(status: str) -> str:
    return f'<span class="mark {status}">{icon(_MARKS[status])}</span>'


def status_badge(status: str) -> str:
    return f'<span class="badge {status}"><i aria-hidden="true"></i>{LABELS[status]}</span>'


def empty_state(symbol: str, title: str, text: str) -> str:
    return f'<div class="empty">{icon(symbol)}<b>{escape(title)}</b><p>{escape(text)}</p></div>'


def panel_head(title: str, note: str = "") -> str:
    return f'<div class="panelhead"><b role="heading" aria-level="2">{escape(title)}</b><small>{escape(note)}</small></div>'


def blank_document(title: str, text: str) -> str:
    """The preview before a file is chosen: an outline of an invoice, so it is clear what will appear."""
    return ('<div class="empty"><div class="ghost" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i></div>'
            f"<b>{escape(title)}</b><p>{escape(text)}</p></div>")


# --- Workflow progress ---


# Who does each of the seven steps. The same three words mark every step in the app.


def actor(name: str) -> str:
    return f'<em class="actor {name.lower()}">{name}</em>'


def _tracker(steps: list[tuple[str, str, str]], live: bool = False) -> str:
    return f'<ol class="tracker{" live" if live else ""}">' + "".join(
        f'<li class="{status}">{_mark(status)}<div><b>{label}</b><small>{word}</small></div></li>'
        for label, status, word in steps) + "</ol>"


def live_tracker(stage: str) -> str:
    """While an analysis runs. The checks take a few milliseconds, so they show as one active group."""
    states = {"uploaded": ["active"] + ["waiting"] * 6,
              "extracting": ["passed", "active"] + ["waiting"] * 5,
              "checking": ["passed", "passed"] + ["active"] * 5}[stage]
    labels = ["Document uploaded", "AI data extraction", *STAGES, "Final decision"]
    return _tracker([(label, state, _WORDS[state]) for label, state in zip(labels, states)], live=True)


def tracker(result: dict) -> str:
    """After an analysis: what each stage actually found."""
    opened, read = bool(result["page_count"]), bool(result["invoice"])

    def worst(names) -> str:
        statuses = [c["status"] for c in result["checks"] if c["name"] in names]
        return next((s for s in ("failed", "warning", "passed", "not_checked") if s in statuses), "skipped")

    steps = [("Document uploaded", "passed" if opened else "failed"),
             ("AI data extraction", "passed" if read else "failed" if opened else "skipped"),
             *((stage, worst(names)) for stage, names in STAGES.items())]
    status = result["status"]
    last = {"approved": "passed", "pending_review": "warning", "rejected": "failed", "replaced": "passed", "processing_error": "skipped"}[status]
    return _tracker([(label, state, _WORDS[state]) for label, state in steps]
                    + [("Final decision", last, "No decision" if status == "processing_error" else LABELS[status])])


def trail(result: dict) -> str:
    """Who did what to this invoice, in order."""
    source, invoice, reviewed = result.get("email"), result["invoice"], result.get("review")
    before = reviewed["system_decision"] if reviewed else {**result, **(result.get("before") or {})}
    pages = f"{result['page_count']} page{'' if result['page_count'] == 1 else 's'}" if result["page_count"] else "The file could not be opened"
    kind = {True: ", scanned image", False: ", text PDF", None: ""}[result["scanned"]]
    steps = [("Intake", "Received", f"By email from {source['sender'] or 'an unknown sender'}" if source else "Uploaded by hand",
              f"{day(result['uploaded_at'])}, {result['uploaded_at'][11:16]} UTC" if result.get("uploaded_at") else "")]
    steps.append(("AI", "Read by Claude" if invoice else "Not read", pages + kind + (
        f". {len(invoice['line_items'])} line item{'' if len(invoice['line_items']) == 1 else 's'} found" if invoice else ""), ""))
    if before["checks"]:
        passed = sum(c["status"] == "passed" for c in before["checks"])
        steps.append(("Rules", "Checked", f"{passed} of {len(before['checks'])} checks passed", ""))
    steps.append(("Rules" if invoice else "Intake", LABELS[before["status"]], reasons(before), ""))
    if asked := result.get("request"):
        steps.append(("Person", "Vendor asked", f"A corrected invoice was requested from {', '.join(asked['to'])}",
                      f"{day(asked['sent_at'])}, {asked['sent_at'][11:16]} UTC"))
    if result["status"] == "replaced":
        steps.append(("Rules", "Replaced", "A corrected invoice from the supplier took its place",
                      f"{day(result['replaced_at'])}, {result['replaced_at'][11:16]} UTC"))
    if reviewed:
        fixed = len(reviewed["changes"])
        steps.append(("Person", LABELS[reviewed["decision"]], f"{reviewed['reviewer']}: {reviewed['reason']}" + (
            f" ({fixed} correction{'' if fixed == 1 else 's'})" if fixed else ""),
            f"{day(reviewed['reviewed_at'])}, {reviewed['reviewed_at'][11:16]} UTC"))
    if (told := result.get("finance")) and told["state"] == "sent":
        steps.append(("Person", "Finance team told", f"{told['by']} sent the daily email to {', '.join(told['to'])}",
                      f"{day(told['at'])}, {told['at'][11:16]} UTC"))
    if result["status"] == "pending_review" and not reviewed:
        steps.append(("Person", "Waiting for a decision", "Nobody has reviewed this yet", ""))
    currency = (invoice or {}).get("currency")
    return '<ol class="trail">' + "".join(
        f"<li>{actor(who)}<div><b>{escape(title)}</b>{bullets(text, currency) if isinstance(text, list) else f"<p>{escape(regroup(text, currency))}</p>"}</div><small>{escape(when)}</small></li>"
        for who, title, text, when in steps) + "</ol>"


# --- One invoice ---


# Where one check reports on several invoice lines: "Line 1 ...; line 2 ...; MTR-3HP: 160 billed to date".
_NEXT_LINE = re.compile(r"; (?=[Ll]ine \d|[^;]+: [\d.,]+ billed to date)")

# Shorter wording for the screen. The record keeps the full text.
_SHORTER = [(re.compile(pattern), short) for pattern, short in (
    (r"([\d.,]+) billed to date, only ([\d.,]+) (ordered|received)", r"\1 billed, \2 \3"),
    (r"([Ll]ine \d+) unit price ([\d.,]+) is ([\d.]+%) above the PO price ([\d.,]*\d)", r"\1: price \2, PO price \4 (+\3)"),
    (r"Already invoiced [\d.,]+ \+ this invoice [\d.,]+ = ([\d.,]+) against a PO of ([\d.,]+) \((\+[\d.]+%), over the ([\d.]+%) tolerance\)",
     r"Total billed \1, PO amount \2 (\3, limit \4)"),
    (r"Tax ([\d.,]+); ([\d.]+%) as on the PO gives ([\d.,]*\d)", r"Tax \1, should be \3 (\2 on the PO)"),
    (r"(?<=needs verification: ).+", lambda found: found[0].replace("_", " ")),
)]
# Findings that can repeat for many items, and the one line that stands for them all.
_REPEATED = {
    re.compile(r" billed, [\d.,]+ ordered$"): "{} items billed above the quantity ordered",
    re.compile(r" billed, [\d.,]+ received$"): "{} items billed above the quantity received",
    re.compile(r"ine \d+: price "): "{} lines priced above the PO",
    re.compile(r"ine \d+ .*is not on the PO$"): "{} lines are not on the PO",
}
_SHOWN = discrepancies.FOLDED  # more findings than this are folded away


def separate(detail: str) -> list[str]:
    parts = _NEXT_LINE.split(detail)
    return [part[0].upper() + part[1:].rstrip(".") + "." for part in parts] if len(parts) > 1 else [detail]


def _listed(texts: list[str], currency: str | None) -> str:
    return "".join(f"<li>{escape(regroup(text, currency))}</li>" for text in texts)


def _grouped(findings: list[str], currency: str | None) -> list[tuple[str, list[str]]]:
    """Each finding in short words, as HTML beside the originals it stands for. A long run of one kind is one entry."""
    pairs = []
    for original in findings:
        text = original
        for pattern, short in _SHORTER:
            text = pattern.sub(short, text)
        pairs.append((text.rstrip("."), original))

    def folded(label: str, items: list) -> tuple[str, list[str]]:
        inner = _listed([text for text, _ in items], currency)
        return f'<details class="more"><summary>{label}</summary><ul>{inner}</ul></details>', [original for _, original in items]

    groups = []
    for pattern, label in _REPEATED.items():
        same = [pair for pair in pairs if pattern.search(pair[0])]
        if len(same) > _SHOWN:
            groups.append(folded(label.format(len(same)), same))
            pairs = [pair for pair in pairs if pair not in same]
    if len(pairs) > _SHOWN + 2:
        groups.append(folded(f"{len(pairs) - _SHOWN} more", pairs[_SHOWN:]))
        pairs = pairs[:_SHOWN]
    return [(escape(regroup(text, currency)), [original]) for text, original in pairs] + groups


def bullets(findings: list[str], currency: str | None) -> str:
    """Findings as short bullet points."""
    return f'<ul class="findings">{"".join(f"<li>{inner}</li>" for inner, _ in _grouped(findings, currency))}</ul>'


def reasons(result: dict) -> list[str]:
    """The stored message, split back into the separate findings it was joined from. No text is dropped."""
    rest, found = result["message"].strip(), []
    details = sorted({c["detail"] for c in result["checks"] if c["detail"]}, key=len, reverse=True)
    while rest:
        detail = next((d for d in details if rest.startswith(d)), None)
        if detail:
            found += separate(detail)
            cut = len(detail)
        else:  # words that came from no check, up to where the next finding starts
            cut = min((i for d in details if (i := rest.find(d)) > 0), default=len(rest))
            found.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    return found


def section(title: str, note: str = "") -> str:
    """Heads each part of the record."""
    return f'<div class="sectionhead"><h3>{escape(title)}</h3><small>{escape(note)}</small></div>'


def summary(result: dict, due: tuple[str, str] | None = None) -> str:
    """The outcome and the figures a reader looks for first, in one line."""
    invoice = result["invoice"] or {}
    cells = [("building", "Supplier", escape(invoice.get("vendor_name") or "Not read")),
             ("coins", "Total (invoice)", escape(money(signed_amount(result), invoice.get("currency")) or "Not read")),
             ("orderdoc", "Purchase order", ", ".join(f"<span>{escape(po)}</span>" for po in (matched(result) or "None matched").split(", ")))]
    if due:
        cells.append(("clock", due[0], escape(due[1])))
    return (f'<section class="summary {result["status"]}"><div>{status_badge(result["status"])}</div>'
            + "".join(f"<div>{icon(symbol)}<span><small>{label}</small><b>{value}</b></span></div>" for symbol, label, value in cells)
            + "</section>")


def _by_order(result: dict) -> dict[str, list[dict]]:
    """The checks made on each purchase order, when an invoice is billed to several. Empty for any other invoice."""
    parts = result.get("allocations") or []
    if len(parts) < 2 or result["invoice"]["document_type"] != "invoice":
        return {}
    return {part["po_number"]: [c for c in result["checks"] if c["detail"].startswith((part["po_number"] + ":", part["po_number"] + " is "))]
            for part in parts}


def _order_state(checks: list[dict]) -> str:
    statuses = {c["status"] for c in checks}
    return "failed" if "failed" in statuses else "warning" if statuses - {"passed"} else "passed"


def _names(orders: list[str]) -> str:
    return " and ".join(filter(None, (", ".join(orders[:-1]), orders[-1])))


def order_split(result: dict) -> str:
    """One card for each purchase order on the invoice, with its own result. Empty unless there are several."""
    if not (found := _by_order(result)):
        return ""
    invoice, states, cards = result["invoice"], {number: _order_state(checks) for number, checks in found.items()}, ""
    for part in result["allocations"]:
        number, order, state = part["po_number"], part["purchase_order"], states[part["po_number"]]
        items = "".join(f'<p>{escape(item["description"] or item["product_code"] or "(no description)")}</p>'
                        for item in (invoice["line_items"][i] for i in part["lines"]))
        stopped = [text for c in found[number] if c["status"] != "passed" for text in separate(c["detail"].removeprefix(number + ": "))]
        why = bullets(stopped, order["currency"]) if stopped else '<ul class="findings"><li>Items, quantities, prices and amount passed every check</li></ul>'
        word, tone = {"passed": ("Passed", "good"), "failed": ("Failed", "bad"), "warning": ("Not compared", "warn")}[state]
        cards += (f'<section class="{state}"><header>{_mark(state)}<div><b>{escape(number)}</b>{items}</div>{_pill(word, tone)}</header>'
                  f'<dl><div><dt>Billed on this invoice</dt><dd>{escape(money(part["amount"], order["currency"]) or "Not read")}</dd></div>'
                  f'<div><dt>PO amount</dt><dd>{escape(money(order["total"], order["currency"]))}</dd></div></dl>{why}</section>')
    stuck = [number for number, state in states.items() if state != "passed"]
    note = f"{len(states) - len(stuck)} passed, {len(stuck)} did not." if stuck else "All passed."
    if result["status"] == "pending_review":
        note += f" The whole invoice waits until {_names(stuck)} is resolved." if stuck else " The invoice waits for another reason, listed below."
    elif result["status"] == "approved" and stuck:
        note += f" A reviewer accepted {_names(stuck)}."
    return f'<div class="ordersplit">{section(f"{len(states)} purchase orders on this invoice", note)}<div>{cards}</div></div>'


def correction(result: dict) -> str:
    """A corrected invoice beside the version it replaces: each value that is different, and whether it was asked for."""
    changes, currency = (result.get("correction") or {}).get("changes"), (result["invoice"] or {}).get("currency")
    if not changes:
        return ""

    def shown(change: dict, value) -> str:
        if value is None:
            return "None"
        return {"money": lambda: money(value, currency), "number": lambda: f"{value:,g}", "date": lambda: day(value)}.get(change["kind"], lambda: value)()

    requested = result["correction"].get("requested", True)
    pills = {True: ("Asked for" if requested else "Corrected", "good"), None: ("Recalculated", "muted"),
             False: ("Not asked for" if requested else "Unexpected", "bad")}
    rows = "".join(f'<tr><th scope="row">{escape(c["field"])}</th><td>{escape(shown(c, c["from"]))}</td><td><b>{escape(shown(c, c["to"]))}</b></td>'
                   f'<td>{_pill("New date", "muted") if c["asked"] is None and c["kind"] == "date" else _pill(*pills[c["asked"]])}</td></tr>' for c in sorted(changes, key=lambda c: (False, True, None).index(c["asked"])))
    check = next((c for c in result["checks"] if c["name"] == "correction"), None)
    note = "" if not check else (f"Only what was {'asked for' if requested else 'found wrong'} has changed." if check["status"] == "passed"
                                 else "Something else needs checking first.")
    if not duplicate_of(result):
        note = f"Not a duplicate. {note}".strip()
    earlier = next((c["from"] for c in changes if c["field"] == "Invoice number"), (result["invoice"] or {}).get("invoice_number"))
    return (f'<div class="changes">{section(f"Corrected version of invoice {earlier or 'with no number'}: what changed", note)}<div class="scroll"><table><thead><tr><th>Value</th>'
            f"<th>Earlier version</th><th>This version</th><th>Result</th></tr></thead><tbody>{rows}</tbody></table></div></div>")


def card_head(symbol: str, title: str, tone: str = "") -> str:
    return f'<div class="cardhead {tone}">{icon(symbol)}<h3>{escape(title)}</h3></div>'


def headline(result: dict) -> str:
    """The reason it is here, as one sentence under the invoice number. A repeat comes before anything else."""
    if result["status"] in ("pending_review", "rejected") and duplicate_of(result):
        detail = next(c["detail"] for c in result["checks"] if c["name"] == "duplicate")
        return f"{unnumbered(detail.split('. ')[0]).rstrip('.')}."
    rows = _discrepancies(result)[0] if result["status"] in ("pending_review", "rejected") else []
    if not (row := discrepancies.focus(rows)):
        found = reasons(result)
        return f"{found[0].split('. ')[0].rstrip('.')}." if found else LABELS[result["status"]] + "."  # the first sentence only
    states = {number: _order_state(checks) for number, checks in _by_order(result).items()}
    if (good := [n for n, s in states.items() if s == "passed"]) and (bad := [n for n, s in states.items() if s == "failed"]):
        return f"{_names(good)} passed, but {_names(bad)} did not."
    if row.kind == "amount":
        return f"{row.label.replace(' on', ' is above', 1) if row.percent is None else f'Total billed is {row.percent:.1f}% above the purchase order'}."
    if row.kind == "price":
        return f"{row.label} is {row.percent:.1f}% above the purchase order."
    return {"quantity": "More is billed than the purchase order allows.", "tax": "Tax is higher than the purchase order allows.",
            "charge": "Some charges were not agreed on the purchase order."}[row.kind]


def _tax_id_advice(result: dict) -> tuple[str, str]:
    """The next step when the only supplier problem is the GSTIN."""
    invoice = Invoice(**result["invoice"])
    if "vendor_tax_id" in invoice.unreadable_fields:
        return "Type in the supplier tax ID", "It is printed but could not be read. Choose Correct a value under Decision."
    printed, charged = normalise_ref(invoice.vendor_tax_id), gst_charged(invoice)[0]
    if charged and not printed:
        return "Ask the vendor for a corrected tax invoice", "GST is charged, but no GSTIN is printed."
    if charged:
        return "Ask the vendor for a bill of supply", "The supplier is recorded as composition, so it may not charge GST."
    if printed:
        return "Correct the supplier's GST status", "A GSTIN is printed, but the vendor record says it is not registered."
    return ("Confirm the supplier's GST registration",
            "If they are unregistered or exempt, record that as vendor_gst_status in the purchase order spreadsheet.")


def suggestion(result: dict) -> tuple[str, str]:
    """What to do first about a waiting invoice, and why."""
    if duplicate_of(result):  # its other failures are mostly side effects of being billed twice
        return "Compare it with the earlier invoice", "Paying both would pay twice."
    row = discrepancies.focus(_discrepancies(result)[0])
    if row:
        return {"amount": ("Confirm the amount with the vendor", "It takes the total billed above what was ordered."),
                "price": ("Confirm the price with the vendor", "The unit price is not the one on the purchase order."),
                "quantity": ("Confirm the quantity with the vendor", "Check what was ordered and what has arrived."),
                "tax": ("Ask the vendor for a corrected invoice", "The tax does not match the purchase order."),
                "charge": ("Confirm the extra charges with the vendor", "They are not on the purchase order.")}[row.kind]
    kinds, failed = exceptions(result), {c["name"] for c in result["checks"] if c["status"] == "failed"}
    supplier = ("Verify the supplier", "Use contact details you already hold.")
    if "vendor_tax_id" in failed and not failed & {"vendor_identity", "vendor_status", "bank_details"}:
        supplier = _tax_id_advice(result)
    for kind, advice in (
            ("Suspicious document", ("Verify the sender before anything else", "Use contact details you already hold.")),
            ("Vendor problem", supplier),
            ("Missing or unclear data", ("Fill in the missing value", "Choose Correct a value under Decision.")),
            ("PO mismatch", ("Choose the right purchase order", "Choose Correct a value under Decision."))):
        if kind in kinds:
            return advice
    return "Review and decide", "Check the findings below against the document."


_REASONS = {"approved": "Approval summary", "pending_review": "Areas of discrepancy", "rejected": "Areas of discrepancy",
            "processing_error": "Processing issue"}
_MARKED_AS = {"amount": "Invoice total", "price": "Unit price", "tax": "Tax", "quantity": "Quantity", "charge": "Extra charge"}


def _discrepancies(result: dict) -> tuple[list[discrepancies.Row], list[tuple[str, list[str]]]]:
    """What is listed as wrong, in the order it is listed: the comparisons of figures, then everything else."""
    currency = (result["invoice"] or {}).get("currency")
    findings = reasons(result)
    for check in result["checks"]:  # a rejection's message names only why it was rejected
        if check["status"] == "failed" and check["detail"] not in result["message"]:
            findings += separate(check["detail"])
    rows, others = discrepancies.compare(findings, result)
    return rows, _grouped(others, currency)


def numbering(result: dict, targets: tuple) -> dict[tuple[str, str], int]:
    """The number of each marked value, by its label and line: its place in the list of discrepancies."""
    if result["status"] not in ("pending_review", "rejected"):
        return {}
    rows, others = _discrepancies(result)
    numbers = {}
    for n, row in enumerate(rows, 1):
        for mark in targets:
            if mark.label == _MARKED_AS[row.kind] and (not row.item or mark.item == row.item):
                numbers.setdefault((mark.label, mark.item), n)
    for n, (_, originals) in enumerate(others, len(rows) + 1):
        checks = {check_name(c["name"]) for c in result["checks"] if c["detail"] and set(originals) & set(separate(c["detail"]))}
        for mark in targets:
            if mark.reason in checks:
                numbers.setdefault((mark.label, mark.item), n)
    return numbers


def _num(n: int) -> str:
    """The number that marks the same thing on the invoice."""
    return f'<b class="num">{n}</b>'


def decision(result: dict) -> str:
    """Why the invoice ended up where it is."""
    status, invoice = result["status"], result["invoice"] or {}
    currency = invoice.get("currency")
    paid_in = ((result.get("purchase_order") or {}).get("currency") if result.get("exchange_rate") else None) or currency
    earlier = duplicate_of(result)
    flag = (f'<div class="repeat">{icon("alert")}<span><b>Duplicate flag.</b> This looks like the same invoice as '
            'an earlier one.</span></div>') if earlier else ""
    rows = []
    if status in ("pending_review", "rejected"):
        rows, others = _discrepancies(result)
        listed = "".join(f"<li>{_num(n)}<div>{inner}</div></li>" for n, (inner, _) in enumerate(others, len(rows) + 1))
        body = f"<h4>{_REASONS[status]}</h4>" + _side_by_side(rows, paid_in) + (f'<ol class="numbered">{listed}</ol>' if listed else "")
    elif status == "replaced":
        body = "<h4>Why it was held</h4>" + bullets(reasons({**result, **result["before"]}), currency)
    else:  # nothing to number; with no decision to review, how to try again is the useful part
        body = bullets(reasons(result) + ([result["next_action"]] if status == "processing_error" else []), currency)
    title, symbol = {"approved": ("Approval summary", "check"), "processing_error": ("Processing issue", "alert"),
                     "replaced": ("Replaced by a corrected invoice", "check")}.get(
        status, ("Discrepancy overview", "alert"))
    return f'<section class="decision {status}">{card_head(symbol, title)}{flag}{_focus(rows, paid_in)}{body}</section>'


def settled(result: dict) -> str:
    """In place of the form when the rules decided and nobody had to."""
    return (f'<div class="settled {result["status"]}">{_mark("failed" if result["status"] == "rejected" else "passed")}'
            f'<div><b>{LABELS[result["status"]]}</b><p>{escape(result["next_action"])}</p></div></div>')


_ABOVE = {"price": "Unit price is above the purchase order", "tax": "Tax is higher than the purchase order allows",
          "charge": "Charges that were not agreed on the purchase order"}


def _focus(rows: list[discrepancies.Row], currency: str | None) -> str:
    """The most important discrepancy, large enough to be read first."""
    row = discrepancies.focus(rows)
    if not row:
        return ""
    if row.kind == "amount":
        title, text = f"{money(row.excess, currency)} above the purchase order", f"{row.label}, including this invoice"
    elif row.kind == "quantity":
        title, text = f"{row.excess:,g} more billed than {row.note.split()[-1]}", row.note
    else:
        title, text = _ABOVE[row.kind], ", ".join(t for t in (row.label, row.note) if t)
    figure = money(row.invoice, currency) if row.percent is None else f"+{row.percent:.1f}%"
    meter = ""
    if row.limit is not None and row.percent:
        meter = (f'<div class="allowed"><i aria-hidden="true"><u style="width:{min(row.limit / row.percent, 1):.2%}"></u></i>'
                 f'<small>Permitted tolerance <b>{row.limit:g}%</b></small><small>Actual <b>+{row.percent:.1f}%</b></small></div>')
    return (f'<div class="focus" role="alert"><strong>{figure}</strong><div><b>{escape(title)}</b><p>{escape(text)}</p></div>{meter}</div>')


def _side_by_side(rows: list[discrepancies.Row], currency: str | None) -> str:
    """Each discrepancy as invoice against purchase order."""
    if not rows:
        return ""

    def shown(row, value):
        return "None" if value is None else f"{value:,g}" if row.kind == "quantity" else number(value, currency)

    body = "".join(
        f'<tr><td>{_num(n)}</td><th scope="row">{escape(row.label)}<small>{escape(row.note)}</small></th><td>{shown(row, row.invoice)}</td><td>{shown(row, row.expected)}</td>'
        f'<td class="over">{"Not agreed" if row.percent is None else f"+{row.percent:.1f}%"}'
        f'<small>{f"{row.limit:g}% allowed" if row.limit is not None else f"+{row.excess:,g}" if row.kind == "quantity" else ""}</small></td></tr>'
        for n, row in enumerate(rows, 1))
    return ('<table class="versus"><thead><tr><th>#</th><th>Discrepancy</th><th>Invoice</th><th>PO</th><th>Variance</th></tr></thead>'
            f"<tbody>{body}</tbody></table>")


def facts(pairs: dict, flagged=(), kind: str = "") -> str:
    """Labelled values. Flagged ones are marked in words as well as colour."""
    cells = "".join(
        f'<div class="{"flag" if label in flagged else ""}"><dt>{escape(label)}'
        f'{"<em>Check</em>" if label in flagged else ""}</dt>'
        f'<dd{"" if value else " class=none"}>{escape(str(value or "Not found"))}</dd></div>'
        for label, value in pairs.items())
    return f'<dl class="facts {kind}">{cells}</dl>'


def invoice_facts(result: dict) -> str:
    """What was read from the invoice: who and when first, then the amounts as they add up."""
    invoice, currency = result["invoice"], result["invoice"]["currency"]
    failed = {c["name"] for c in result["checks"] if c["status"] == "failed"}
    tax = [t["amount"] for t in invoice["tax_lines"]]
    printed = ", ".join(po_references(Invoice(**invoice)))
    used = matched(result) or ("Choose: " + ", ".join(result["candidates"]) if result["candidates"] else None)
    pairs = {"Supplier": invoice["vendor_name"], "Supplier tax ID": invoice["vendor_tax_id"],
             "Invoice number": invoice["invoice_number"], "Invoice date": day(invoice["invoice_date"])}
    extra = {"Due date": day(invoice["due_date"]), "Bank account": ", ".join(invoice.get("bank_accounts") or [])}
    pairs |= {label: value for label, value in extra.items() if value}
    if invoice["document_type"] == "credit_note":
        pairs |= {"Credits invoice": ", ".join(invoice.get("credited_invoice_numbers") or []), "Matched PO": used}
    elif printed and printed == used:
        pairs["Purchase order"] = used
    else:
        pairs |= {"PO on invoice": printed, "Matched PO": used}
    sums = {"Subtotal": money(invoice["subtotal"], currency)}
    sums |= {label: money(-abs(value) if label == "Discount" else value, currency) for label, value in (
        ("Discount", invoice["discount"]), ("Freight", invoice["freight"]), ("Other charges", invoice["other_charges"])) if value}
    sums |= {"Tax": money(sum(tax) if tax and None not in tax else None, currency), "Invoice total": money(signed_amount(result), currency)}
    flagged = {label for label, names in _FIELD_CHECKS.items() if names & failed}
    if "mandatory_fields" in failed:
        flagged |= {label for label in ("Supplier", "Invoice number", "Invoice date", "Invoice total") if not (pairs | sums)[label]}
    return (f'<section class="details"><header><b>Read from the invoice</b></header>{facts(pairs, flagged, "list")}'
            f'{facts(sums, flagged, "list sums")}</section>')


_ABOUT = {"Data validation": "Invoice fields, supplier and tax details", "Purchase order matching": "Order, status, dates and currency",
          "Financial verification": "Amount, price and quantity checks", "Duplicate detection": "Check for duplicate invoices"}


def checks(items: list[dict], currency: str | None) -> str:
    """One dropdown per stage, shaded by its worst check."""
    groups, order = [], ("failed", "warning", "not_checked", "passed")
    for title, names in STAGES.items():
        rows = sorted((c for c in items if c["name"] in names), key=lambda c: order.index(c["status"]))  # problems first
        if not rows:
            continue
        passed = sum(c["status"] == "passed" for c in rows)
        state = {"failed": "failed", "passed": "passed"}.get(rows[0]["status"], "warning")
        listed = ""
        for c in rows:
            name, detail = check_name(c["name"]), bullets(separate(c["detail"]), currency)
            if c["status"] == "passed":  # one line; the detail opens on a click
                listed += f'<details><summary>{_mark("passed")}<span>{name}</span></summary>{detail}</details>'
            else:
                listed += f'<div class="problem">{_mark(c["status"])}<div><b>{name}</b><small>{_WORDS[c["status"]]}</small>{detail}</div></div>'
        groups.append(f'<details class="group {state}">'
                      f'<summary>{_mark(state)}<span>{title}<em>{_ABOUT[title]}</em></span><small>{passed} of {len(rows)} passed</small></summary>'
                      f'<div class="rows">{listed}</div></details>')
    return f'<div class="checks">{"".join(groups)}</div>'


def _ring(parts: list[tuple[float, str]], centre: str, label: str, size: str = "") -> str:
    """A circle filled by shares of one whole. It is drawn with a gradient, because st.html removes SVG."""
    at, stops = 0.0, []
    for share, colour in parts:
        end = min(at + max(share, 0), 1)
        stops.append(f"var(--{colour}) {at:.2%} {end:.2%}")
        at = end
    stops.append(f"var(--line) {at:.2%} 100%")
    return (f'<div class="ring {size}" style="background:conic-gradient({", ".join(stops)})" role="img" aria-label="{escape(label)}">'
            f"<span>{centre}</span></div>")


def _pill(text: str, tone: str) -> str:
    return f'<span class="pill {tone}">{escape(text)}</span>'


def po_rings(result: dict) -> str:
    """How much of each PO this invoice and the earlier ones use. The figures read as a sum: the PO amount, less what is billed."""
    parts = result.get("allocations") or ([{"purchase_order": result["purchase_order"], "billed_before": result.get("billed_before")}]
                                          if result.get("purchase_order") else [])
    if not parts:
        return ('<div class="porings"><section><header><b>Purchase order</b></header>'
                '<p>No purchase order is matched yet, so there is nothing to compare with.</p></section></div>')
    invoice = result["invoice"]
    amounts = {number: amount for number, amount, *_ in allocated(result)}
    failed = [c["detail"] for c in result["checks"] if c["name"] == "amount" and c["status"] == "failed"]
    cards = ""
    for part in parts:
        order, before = part["purchase_order"], part.get("billed_before")
        currency, limit, this = order["currency"], order["total"], amounts.get(order["po_number"])
        about = f'{order["status"].replace("_", " ").capitalize()}. Valid {day(order["po_date"])} to {day(order["valid_until"])}'
        title = f'<div><b>{escape(order["po_number"])}</b><small>{escape(about)}</small></div>'
        foreign = invoice["currency"] != currency and not result.get("exchange_rate")
        if foreign or this is None or before is None or not limit:
            why = "The invoice is in another currency" if foreign else "There is no amount to compare"
            cards += (f'<section><header>{title}{_pill("Not compared", "muted")}</header>'
                      f'<p>{why}. PO amount {escape(money(limit, currency))}.</p></section>')
            continue
        total = before + this
        above, share = max(total - limit, 0), total / limit
        above = above if above > 0.005 else 0
        over = any(len(parts) == 1 or d.startswith(order["po_number"] + ":") for d in failed)
        tone = "bad" if over else "warn" if above else "good"
        verdict = (f"{share - 1:.1%} over the PO" if over else f'Within the {order["tolerance_percent"]:g}% tolerance') if above else (
            "Check the amount" if over else "Within PO")
        name = "This credit note" if invoice["document_type"] == "credit_note" else "This invoice"
        if len(parts) == 1 and result.get("exchange_rate"):
            name += f' ({money(invoice["total_amount"], invoice["currency"])} at {result["exchange_rate"]:g})'
        key = [("", "PO amount", limit), ("busy", "Already invoiced", before), ("good", name, this)]
        rows = "".join(f'<li><i{f" style=background:var(--{colour})" if colour else ""}></i>{escape(label)}<b>{escape(money(value, currency))}</b></li>'
                       for colour, label, value in key)
        rows += (f'<li class="sum {tone}"><i style="background:var(--{tone if above else "line"})"></i>{"Above the PO" if above else "Left on the PO"}'
                 f'<b>{escape(money(above or limit - total, currency))}</b></li>')
        # What goes above the PO is the last slice, so it is taken off this invoice first. A credit note only takes away.
        whole, new = max(total, limit), max(this, 0)
        inside = max(new - above, 0)
        ring = _ring([((total - above - inside) / whole, "busy"), (inside / whole, "good"), (above / whole, tone)],
                     f'<strong>{share:.0%}</strong><small>of PO invoiced</small>', f'{share:.0%} of the PO amount is invoiced', "large")
        cards += f'<section><header>{title}{_pill(verdict, tone)}</header><div>{ring}<ul>{rows}</ul></div></section>'
    return f'<div class="porings">{cards}</div>'


def _measure(caption: str, value: float | None, limit: float, tone: str, pair: tuple[str, str], notes: list[str]) -> str:
    """A ring for the share of the PO, beside the two figures it compares. The notes are escaped by the caller."""
    centre = "–" if value is None or not limit else f"{value / limit:.0%}"
    ring = _ring([(value / limit if value is not None and limit else 0, tone)], f"<strong>{centre}</strong>", f"{caption}: {centre} of the PO")
    note = "".join(f"<small>{n}</small>" for n in notes)
    return (f'<td class="measure"><em>{caption}</em><div>{ring}<dl><dt>Invoice</dt><dd>{pair[0]}</dd>'
            f"<dt>PO</dt><dd>{pair[1]}</dd></dl></div>{note}</td>")


def line_comparison(invoice: dict, order: dict | None, allocations: list[dict] = (), rate: float | None = None,
                    checks: list[dict] = ()) -> str:
    """Each invoice line against its PO line: a ring for the quantity and one for the unit price, then the result."""
    purchase = PurchaseOrder(**order) if order else None
    by_line = {i: PurchaseOrder(**part["purchase_order"]) for part in allocations for i in part["lines"]}
    currency, rows = invoice["currency"], ""
    failed = " ".join(c["detail"] for c in checks if c["name"] in ("line_match", "goods_receipt") and c["status"] == "failed")
    priced = "Unit price" + (" (with tax)" if invoice["prices_include_tax"] else "")
    for index, raw in enumerate(invoice["line_items"]):
        purchase = by_line.get(index, purchase)
        item = LineItem(**raw)
        line = find_line(item, purchase) if purchase else None
        small = " · ".join(filter(None, (item.product_code, purchase.po_number if by_line else None)))
        quantity = "Not read" if item.quantity is None else f"{item.quantity:,g}"
        price = "Not read" if item.unit_price is None else number(item.unit_price, currency)
        pills = []
        if not line:
            cells = "".join(f'<td class="measure"><em>{caption}</em><div><dl><dt>Invoice</dt><dd>{value}</dd></dl></div></td>'
                            for caption, value in (("Quantity", quantity), (priced, price)))
            pills = [("Not on the PO", "bad") if purchase else ("No PO", "muted")]
        else:
            converted = None if item.quantity is None else float(in_po_units(item, line))
            to_date = re.search(re.escape(line.product_code) + r": ([\d.]+) billed to date, only (\S+) (ordered|received)", failed)
            missing = bool(to_date) and to_date[3] == "received"  # within the order, but the goods are not all here
            packed = converted is not None and converted != item.quantity  # billed in packs, ordered in units
            more = bool(to_date) or converted is not None and converted > line.quantity
            notes = [f"{quantity} {escape(item.unit)} = {converted:,g} {escape(line.unit)}"] if packed else []
            notes += [f"{float(to_date[1]):,g} billed to date" + (f", {to_date[2]} received" if missing else "")] if to_date else []
            cells = _measure("Quantity", converted, line.quantity, "bad" if more else "good",
                             ("Not read" if converted is None else f"{converted:,g}", f"{line.quantity:,g}"), notes)
            net = None if item.unit_price is None or (currency != purchase.currency and not rate) else (
                float(net_price(item, Invoice(**invoice), purchase, line)) * (rate or 1))
            gap = net / line.unit_price - 1 if net is not None and line.unit_price else 0
            tone = "good" if gap < 0.0005 else "warn" if gap * 100 <= purchase.tolerance_percent else "bad"
            shown, caption, notes = price, priced, []
            if packed and net is not None:  # both prices are then per PO unit
                shown, caption = number(net, purchase.currency), f"Price per {escape(line.unit)}"
                notes = [f"Billed at {price} per {escape(item.unit)}"]
            cells += _measure(caption, net, line.unit_price, tone, (shown, number(line.unit_price, purchase.currency)), notes)
            if more:
                pills.append(("Not all received" if missing else "Quantity over", "bad"))
            if tone != "good":
                pills.append((f"Price {gap:+.1%}", tone))
            if not pills:
                pills = [("Not compared", "muted") if converted is None or net is None else ("Within PO", "good")]
        rows += (f'<tr><td class="item"><b>{escape(item.description or "(no description)")}</b><small>{escape(small)}</small></td>{cells}'
                 f'<td class="amount"><em>Amount</em>{number(item.line_total, currency)}</td>'
                 f'<td class="result">{"".join(_pill(*p) for p in pills)}</td></tr>')
    return ('<div class="scroll"><table class="linerings"><thead><tr><th>Item</th><th>Quantity</th>'
            f"<th>{priced}</th><th>Amount</th><th>Result</th></tr></thead><tbody>{rows}</tbody></table></div>")


# --- Figures ---


def flow(counts: dict[str, int]) -> str:
    """How far invoices got without a person, and who handled them."""
    total = counts["received"]
    unread, uploaded = total - counts["read"], total - counts["email"]
    steps = [("Intake", "Received", total, f"{counts['email']} by email, {uploaded} uploaded"),
             ("AI", "Read by Claude", counts["read"], f"{unread} could not be read" if unread else "Every file was read"),
             ("Rules", "Decided automatically", counts["rules"], "No person was needed"),
             ("Person", "Sent to a person", counts["person"], f"{counts['open']} still waiting" if counts["open"] else "None waiting")]
    return '<ol class="flow">' + "".join(
        f'<li class="{who.lower()}">{actor(who)}<b>{label}</b><div><strong>{n}</strong><span>{n / total:.0%}</span></div>'
        f'<i aria-hidden="true"><u style="width:{n / total:.0%}"></u></i><small>{escape(note)}</small></li>'
        for who, label, n, note in steps) + "</ol>"


def due_groups(rows: list[dict]) -> str:
    """Waiting invoices by how soon they must be paid. Each row: name, count and value, already worded."""
    total = sum(row["count"] for row in rows)
    return '<ol class="flow due">' + "".join(
        f'<li><b>{escape(row["name"])}</b><div><strong>{row["count"]}</strong></div>'
        f'<i aria-hidden="true"><u style="width:{row["count"] / total:.0%}"></u></i><small>{escape(row["value"])}</small></li>'
        for row in rows) + "</ol>"


def split(counts: dict[str, int]) -> str:
    """Outcomes as one bar. The figures are in the breakdown below it."""
    return '<div class="split" aria-hidden="true">' + "".join(
        f'<i class="{status}" style="flex:{n}"></i>' for status, n in counts.items() if n) + "</div>"


def breakdown(rows: list[tuple[str, str, str]]) -> str:
    """One line per outcome: (status, value, note), with the colour that the charts use for it."""
    return '<ul class="breakdown">' + "".join(
        f'<li class="{status}"><i aria-hidden="true"></i><span>{LABELS[status]}</span><b>{escape(value)}</b><small>{escape(note)}</small></li>'
        for status, value, note in rows) + "</ul>"


def pie_key(counts: dict[str, int], colours: dict[str, str]) -> str:
    """Names each slice of a pie chart, with its count and share."""
    total = sum(counts.values())
    return '<ul class="breakdown">' + "".join(
        f'<li><i aria-hidden="true" style="background:var(--{colours[name]})"></i><span>{escape(name)}</span><b>{n}</b><small>{n / total:.0%}</small></li>'
        for name, n in counts.items()) + "</ul>"


def ranking(rows: list[dict]) -> str:
    """Vendors in order. Each row: vendor, count, value and days waited, already worded."""
    most = max(row["count"] for row in rows)
    body = "".join(
        f'<tr><td class="place">{n}</td><th scope="row">{escape(row["vendor"])}</th>'
        f'<td class="share"><i aria-hidden="true"><u style="width:{row["count"] / most:.0%}"></u></i><b>{row["count"]}</b></td>'
        f'<td>{escape(row["value"])}</td><td>{escape(row["waited"])}</td></tr>'
        for n, row in enumerate(rows, 1))
    return ('<div class="ranking"><table><thead><tr><th>Rank</th><th>Vendor</th><th>Under review</th><th>Value</th><th>Oldest waiting</th></tr></thead>'
            f"<tbody>{body}</tbody></table></div>")


def colour_key(statuses=LABELS) -> str:
    return '<ul class="key">' + "".join(f'<li class="{s}"><i aria-hidden="true"></i>{label}</li>' for s, label in LABELS.items() if s in statuses) + "</ul>"


def bars(counts: list[tuple[str, int]]) -> str:
    """Counts as bars, the longest one full width."""
    most = max(n for _, n in counts)
    return '<div class="meters bars">' + "".join(
        f'<div><span>{escape(label)}</span><b>{n}</b><i><u style="width:{n / most:.0%}"></u></i></div>' for label, n in counts) + "</div>"


def hero(number: int, title: str, text: str) -> str:
    """The one thing to act on. It leads its page."""
    figure = f"<strong>{number}</strong>" if number else icon("check")
    return f'<div class="hero">{figure}<div><b>{escape(title)}</b><p>{escape(text)}</p></div></div>'


def strip(count: int) -> list:
    """Places for supporting figures, joined in one quiet panel so they do not compete with the page's main task."""
    return st.container(key="strip", border=True).columns(count, gap="small")


def tile(slot, label: str, value, help: str | None = None, note: str | None = None) -> None:
    """One figure in a strip."""
    box = slot.container(key=f"tile_{label.lower().replace(' ', '_')}")
    box.metric(label, value, help=help, delta=note, delta_color="off", delta_arrow="off")
