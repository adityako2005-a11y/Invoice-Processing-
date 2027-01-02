"""How an invoice looks in a list: its tags, name, time and amount. Shared by the listing pages."""

from datetime import datetime
from html import escape

from . import components, insight
from .text import money, number

TONES = {"approved": "green", "pending_review": "orange", "rejected": "red", "replaced": "violet", "processing_error": "gray"}
SYMBOLS = {"approved": "check", "pending_review": "clock", "rejected": "x", "replaced": "check", "processing_error": "alert"}
KIND_TONES = {"Duplicate invoice": "yellow", "Amount discrepancy": "red", "Vendor problem": "orange", "PO mismatch": "violet",
              "Missing or unclear data": "blue", "Suspicious document": "red", "Above approval limit": "violet", "Unexpected change": "red"}
OPEN, REVIEW, VENDOR = "Open invoice", "Review and decide", "Show this vendor only"


def _tag(text: str, tone: str, symbol: str = "") -> str:
    return f'<span class="tag {tone}">{components.icon(symbol) if symbol else ""}{escape(text)}</span>'


def _status(run: dict) -> str:
    return _tag(insight.LABELS[run["status"]], TONES[run["status"]], SYMBOLS[run["status"]])


def _kinds(run: dict) -> str:
    return "".join(_tag(kind, KIND_TONES.get(kind, "gray")) for kind in insight.exceptions(run)) or '<span class="none">–</span>'


def _name(run: dict) -> str:
    return insight.field(run, "invoice_number") or run["filename"]


def _received(run: dict) -> str:
    return f"{datetime.fromisoformat(run['uploaded_at']):%d %b, %H:%M}"


def _amount(run: dict, single: bool) -> str:
    """With its currency only when the list holds several."""
    value, currency = insight.amount(run), insight.field(run, "currency")
    return escape(number(value, currency) if single or value is None else money(value, currency))


# A click anywhere on a row's text presses that row's own number, which opens it.
ROWS_OPEN = """<script>(() => {
  const list = document.querySelector('.st-key-reg_list');
  if (!list || list.dataset.wired) return;
  list.dataset.wired = '1';
  list.addEventListener('click', event => {
    const row = event.target.closest('.regrow:not(.head)');
    if (row && !String(getSelection())) row.closest('[class*="st-key-regline_"]')?.querySelector('[class*="_open_"] button')?.click();
  });
})()</script>"""
