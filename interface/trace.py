"""Every value read from an invoice beside the place it is printed. Builds the HTML and the script; no Streamlit here."""

from html import escape
from typing import NamedTuple

from apkit.matching import po_references
from apkit.models import Invoice

from .components import icon
from .insight import amount as signed_amount
from .marks import Target, dates, figures, targets
from .text import day, money, number


class Field(NamedTuple):
    group: str
    label: str
    value: str  # as shown; empty when it was not found
    state: str  # passed, failed, warning, or empty when no check is about it
    targets: tuple[Target, ...] = ()  # where it is printed


# The checks that speak for each value.
_CHECKS = {
    "Invoice number": {"duplicate"}, "Invoice date": {"invoice_date", "po_validity"}, "Currency": {"currency"},
    "Purchase order": {"po_match", "po_status", "po_reference"}, "Credits invoice": {"credit_match"},
    "Supplier": {"vendor_identity", "vendor_status"}, "Supplier tax ID": {"vendor_tax_id"}, "Bank account": {"bank_details"},
    "Subtotal": {"subtotal"}, "Freight": {"extra_charges"}, "Other charges": {"extra_charges"}, "Tax": {"tax", "po_tax"},
    "Invoice total": {"total", "amount", "credit_amount", "approval_limit"},
}
_REQUIRED = ("Supplier", "Invoice number", "Invoice date", "Invoice total")


def fields(result: dict) -> list[Field]:
    """The header values, in the order an invoice is read, then one entry for each line."""
    raw, statuses = result["invoice"], {}
    invoice, currency = Invoice(**raw), raw["currency"]
    for check in result["checks"]:
        statuses.setdefault(check["name"], set()).add(check["status"])

    def state(label: str, value: str) -> str:
        if not value and label in _REQUIRED:
            return "failed"
        found = set().union(*(statuses.get(name, set()) for name in _CHECKS.get(label, ())))
        return next((s for s in ("failed", "warning", "passed") if s in found), "")

    listed = []

    def add(group: str, label: str, value, texts=(), last: bool = False, optional: bool = False, name: str = "") -> None:
        """`name` is what to call it when that differs from the value its checks are listed under."""
        if value or not optional:
            mark = (Target(label, "", "read", tuple(t for t in texts if t), last=last),) if value and any(texts) else ()
            listed.append(Field(group, name or label, value or "", state(label, value), mark))

    add("Invoice", "Invoice number", invoice.invoice_number, (invoice.invoice_number,))
    add("Invoice", "Invoice date", day(invoice.invoice_date), dates(invoice.invoice_date))
    add("Invoice", "Due date", day(invoice.due_date), dates(invoice.due_date), optional=True)
    for reference in po_references(invoice) or [""]:
        add("Invoice", "Purchase order", reference, (reference,))
    for reference in invoice.credited_invoice_numbers:
        add("Invoice", "Credits invoice", reference, (reference,))
    add("Invoice", "Currency", currency, (currency,))
    add("Supplier", "Supplier", invoice.vendor_name, (invoice.vendor_name,), name="Name")
    add("Supplier", "Supplier tax ID", invoice.vendor_tax_id, (invoice.vendor_tax_id,), name="Tax ID")
    for account in invoice.bank_accounts:
        add("Supplier", "Bank account", account, (account,))
    add("Amounts", "Subtotal", money(invoice.subtotal, currency), figures(invoice.subtotal),
        last=invoice.subtotal != invoice.total_amount)  # a single line repeats it above
    for label, value in (("Discount", invoice.discount), ("Freight", invoice.freight), ("Other charges", invoice.other_charges)):
        add("Amounts", label, money(value, currency) if value else "", figures(value), optional=True)
    for line in invoice.tax_lines:
        rate = "" if line.rate_percent is None else f" {line.rate_percent:g}%"
        add("Amounts", "Tax", money(line.amount, currency), figures(line.amount), name=f"{line.name or 'Tax'}{'' if rate.strip() in (line.name or '') else rate}")
    add("Amounts", "Invoice total", money(signed_amount(result), currency), figures(invoice.total_amount), last=True, name="Total")

    wrong = targets(result)
    for n, item in enumerate(invoice.line_items, 1):
        words = " ".join((item.description or "").split()[:3])
        anchor = tuple(t for t in (item.product_code, words) if t)
        quantity = () if item.quantity is None else (f"{item.quantity:g}", *figures(item.quantity))
        marks = tuple(Target(f"Line {n}", part, "read", texts, anchor) for part, texts in (
            ("Item", tuple(t for t in (item.description, *anchor) if t)), ("Quantity", quantity),
            ("Unit price", figures(item.unit_price)), ("Amount", figures(item.line_total))) if texts and anchor)
        found = {t.status for t in wrong if t.item and t.item in (str(n), item.product_code)}
        price = "price not read" if item.unit_price is None else number(item.unit_price, currency)
        count = "Quantity not read" if item.quantity is None else f"{item.quantity:,g} {item.unit or ''}".strip()
        listed.append(Field("Lines", item.description or item.product_code or "(no description)",
                            f"{count} × {price}\n{number(item.line_total, currency)}",
                            next((s for s in ("failed", "warning") if s in found), "passed" if result["purchase_order"] or result.get("allocations") else ""), marks))
    return listed


def owned(listed: list[Field]) -> tuple[tuple[int, Target], ...]:
    """Each place to look for, with the number of the field it belongs to."""
    return tuple((i, target) for i, field in enumerate(listed) for target in field.targets)


_STATES = {"passed": ("check", "Checked"), "failed": ("x", "Check this"), "warning": ("alert", "Look at this")}


def _state(field: Field) -> str:
    if not field.value and field.state != "failed":
        return '<span class="tstate"></span>'
    if not field.state:
        return '<span class="tstate">Read</span>'
    symbol, word = _STATES[field.state]
    return f'<span class="tstate {field.state}">{word if field.value else "Missing"}{icon(symbol)}</span>'


def _row(i: int, field: Field, page: int | None, value: str) -> str:
    name, inner = escape(field.label), f"{value}{_state(field)}"
    if page is None:  # nothing to point at
        return f'<div class="trow {field.state}"><span class="tname">{name}</span>{inner}</div>'
    return (f'<button type="button" class="trow {field.state}" data-f="{i}" data-p="{page + 1}" aria-pressed="false" title="Show on the invoice">'
            f'<span class="tname">{name}</span>{inner}</button>')


def note(readable: bool) -> str:
    if readable:
        return '<div class="tnote"><b>Values are traced to the invoice.</b><span>Click a field to see where it is printed.</span></div>'
    return '<div class="tnote off"><b>This is a scanned image.</b><span>Its values were read, but they cannot be pointed at on the page.</span></div>'


def header_rows(listed: list[Field], pages: dict[int, int]) -> str:
    """`pages` is the page each field was found on, by the field's number."""
    html, group = "", None
    for i, field in enumerate(listed):
        if field.group == "Lines":
            continue
        if field.group != group:
            group = field.group
            html += f'<h4 class="tgroup">{group}</h4>'
        shown = escape(field.value) if field.value else "<em>Not found</em>"
        html += _row(i, field, pages.get(i), f'<span class="tvalue">{shown}</span>')
    return f'<div class="tfields">{html}</div>'


def line_rows(listed: list[Field], pages: dict[int, int]) -> str:
    html = ""
    for i, field in enumerate(listed):
        if field.group == "Lines":
            count, amount = field.value.split("\n")
            html += _row(i, field, pages.get(i), f'<span class="tvalue"><b>{escape(amount)}</b><small>{escape(count)}</small></span>')
    return f'<div class="tfields tlines">{html or "<p>No line items were read.</p>"}</div>'


# Joins each field to its box, and picks one when it is clicked. It only draws: nothing is sent to the app, except that a
# value on another page presses the viewer's own page buttons. Values from the invoice never enter the script.
SCRIPT = """<script>(() => {
  const root = document.querySelector('.st-key-trace');
  if (!root || root.dataset.wired) return;
  root.dataset.wired = '1';
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('class', 'tracelines');
  svg.setAttribute('aria-hidden', 'true');
  root.appendChild(svg);
  let picked = null, hovered = null, goal = null, left = null, queued = false;
  const make = (name, values, on) => {
    const part = document.createElementNS(NS, name);
    for (const key in values) part.setAttribute(key, values[key]);
    if (on) part.setAttribute('class', 'on');
    svg.appendChild(part);
  };
  const draw = () => {
    queued = false;
    svg.replaceChildren();
    const canvas = root.querySelector('.canvas');
    if (!canvas) return;
    const page = Number(canvas.dataset.page);
    if (goal !== null && page !== goal && page !== left) {
      left = page;
      root.querySelector(`[class*="st-key-${goal > page ? 'next' : 'back'}_"] button`)?.click();
    }
    const box = root.getBoundingClientRect(), view = canvas.getBoundingClientRect(), active = hovered ?? picked;
    for (const row of root.querySelectorAll('.trow[data-f]')) {
      const f = row.dataset.f, on = f === active, seen = row.offsetParent !== null;
      row.classList.toggle('on', on);
      row.setAttribute('aria-pressed', f === picked);
      const spots = [...canvas.querySelectorAll(`.spot[data-f="${f}"]`)];
      for (const s of spots) { s.classList.toggle('on', on); s.classList.toggle('quiet', !seen && !on); }
      if (!seen || !spots.length) continue;
      if (goal === page && f === picked) {
        goal = left = null;
        const s = spots[0].getBoundingClientRect();
        if (s.top < view.top || s.bottom > view.bottom) canvas.scrollBy({top: s.top - view.top - view.height / 2, behavior: 'smooth'});
      }
      const end = spots.map(s => s.getBoundingClientRect()).reduce((a, b) => b.right > a.right ? b : a);
      const r = row.getBoundingClientRect(), y1 = end.top + end.height / 2, y2 = r.top + r.height / 2;
      if (r.left < view.right || y1 < view.top || y1 > view.bottom || end.right > view.right) continue;
      const list = row.closest('.tfields').getBoundingClientRect();
      if (y2 < list.top || y2 > list.bottom) continue;
      const a = end.right - box.left, b = r.left - box.left, ya = y1 - box.top, yb = y2 - box.top, bend = view.right - box.left - 6;
      make('path', {d: `M${a} ${ya} H${Math.max(a, bend - 26)} C${bend + 8} ${ya} ${bend - 8} ${yb} ${b} ${yb}`}, on);
      make('circle', {cx: a, cy: ya, r: 3}, on);
      make('circle', {cx: b, cy: yb, r: 3}, on);
    }
  };
  const queue = () => { if (!queued) { queued = true; requestAnimationFrame(draw); } };
  root.addEventListener('click', event => {
    const hit = event.target.closest('.trow[data-f], .spot[data-f]');
    if (hit) {
      const again = hit.dataset.f === picked;
      picked = again ? null : hit.dataset.f;
      hovered = null;
      const row = root.querySelector(`.trow[data-f="${hit.dataset.f}"]`);
      goal = again || !row ? null : Number(row.dataset.p);
      left = null;
      if (hit.matches('.spot')) row?.scrollIntoView({block: 'nearest', behavior: 'smooth'});
    }
    queue();
    setTimeout(queue, 250);
  });
  root.addEventListener('pointerover', event => {
    const f = event.target.closest('.trow[data-f], .spot[data-f]')?.dataset.f ?? null;
    if (f !== hovered) { hovered = f; queue(); }
  });
  root.addEventListener('pointerleave', () => { hovered = null; queue(); });
  new MutationObserver(all => { if (all.some(m => !svg.contains(m.target))) queue(); }).observe(root, {childList: true, subtree: true});
  new ResizeObserver(queue).observe(root);
  const moved = () => root.isConnected ? queue() : document.removeEventListener('scroll', moved, true);
  document.addEventListener('scroll', moved, true);
  queue();
})()</script>"""
