"""Turning stored values into text for the screen."""

import re
from datetime import date


def plain(text) -> str:
    """Text that Streamlit's Markdown will show exactly as written."""
    return re.sub(r"([\\`*_{}\[\]<>#$|~:])", r"\\\1", str(text))


def _indian(whole: str) -> str:
    head, tail = whole[:-3], whole[-3:]
    return ",".join(re.findall(r"\d{1,2}(?=(?:\d{2})*$)", head) + [tail])


def number(value, currency: str | None = None) -> str:
    """Two decimals. Rupees are grouped as lakh and crore: 11,00,000.00."""
    if value is None:
        return "–"
    if currency != "INR":
        return f"{value:,.2f}"
    whole, cents = f"{abs(value):.2f}".split(".")
    return f"{'-' if value < 0 else ''}{_indian(whole)}.{cents}"


def money(value, currency: str | None, decimals: bool = True) -> str | None:
    if value is None:
        return None
    text = number(value, currency)
    if not decimals:
        text = number(round(value), currency)[:-3]
    sign, text = ("-", text[1:]) if text.startswith("-") else ("", text)
    return sign + (f"₹{text}" if currency == "INR" else f"{currency or ''} {text}".strip())


def unnumbered(text: str) -> str:
    """Run numbers are for the record, not for the screen."""
    text = re.sub(r"(awaiting review) in RUN-\d{4}-\d+", r"\1", text)
    text = re.sub(r"\bin RUN-\d{4}-\d+", "earlier", text)
    return re.sub(r"\bRUN-\d{4}-\d+", "an earlier invoice", text)


def regroup(text: str, currency: str | None) -> str:
    """A stored message with its large numbers grouped the same way as the rest of the screen."""
    text = unnumbered(text)
    if currency != "INR":
        return text
    return re.sub(r"(?<![\w.,])\d{1,3}(?:,\d{3})+(?=\.\d{2}(?!\d))",
                  lambda found: _indian(found[0].replace(",", "")), text)


def due_in(on: date, today: date) -> str:
    """How close a due date is. Beyond a week, the date says more than a count."""
    days = (on - today).days
    if days < 0:
        return f"{-days} day{'' if days == -1 else 's'} overdue"
    return "Today" if days == 0 else f"In {days} day{'' if days == 1 else 's'}" if days <= 7 else day(on.isoformat())


def day(iso: str | None) -> str | None:
    """2026-12-10 as 10 Dec 2026. Anything that is not a date is shown as it is."""
    try:
        return f"{date.fromisoformat(iso[:10]):%d %b %Y}" if iso else None
    except ValueError:
        return iso
