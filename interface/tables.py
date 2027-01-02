"""The invoice and purchase order tables: badges, pages and a button on each row."""

import csv
import io

import streamlit as st

from . import insight
from .text import unnumbered
from .insight import EXCEPTIONS, LABELS, NOT_AN_INVOICE, UNREADABLE

PAGE_SIZE = 10
AMOUNT = st.column_config.NumberColumn(format="localized")
STATUS = st.column_config.MultiselectColumn(options=list(LABELS.values()), color=["green", "orange", "red", "violet", "gray"])
PO_STATUS = st.column_config.MultiselectColumn(options=["Open", "On hold", "Closed", "Cancelled"],
                                               color=["green", "orange", "gray", "red"])
TAGS = st.column_config.MultiselectColumn(width=165, options=[*EXCEPTIONS, NOT_AN_INVOICE, UNREADABLE],
                                          color=["yellow", "red", "orange", "violet", "blue", "red", "violet", "red", "gray", "gray"])


def export(runs: list[dict], terms: int = 0) -> bytes:
    """Invoices as CSV. A leading = + - or @ is defused, because a supplier's text must not run as a formula."""
    def safe(value):
        return "'" + value if isinstance(value, str) and value[:1] in "=+-@\t\r" and value else value

    out = io.StringIO()
    rows = csv.writer(out)
    rows.writerow(["Status", "Invoice number", "Vendor", "Invoice date", "Amount", "Currency", "Matched PO",
                   "Exception type", "Reason", "Submitted (UTC)", "Method of receipt", "Payment due", "Due date source"])
    for r in runs:
        due = insight.due(r, terms)
        rows.writerow([safe(v) for v in (
            LABELS[r["status"]], insight.field(r, "invoice_number"), insight.vendor(r), insight.field(r, "invoice_date"),
            insight.amount(r), insight.field(r, "currency"), insight.matched(r),
            ", ".join(insight.exceptions(r)), unnumbered(r["message"]), r["uploaded_at"][:16],
            "Mail" if r.get("email") else "Externally uploaded",
            due and due.on.isoformat(), due and ("Printed" if due.printed else f"Estimated, {terms} days"))])
    return out.getvalue().encode("utf-8-sig")  # the mark lets Excel read it as UTF-8


def _open(click_key: str, target: str, ids: list[str]) -> None:
    if click := st.session_state.get(click_key):
        st.session_state[target] = ids[click["row"]]


def table(rows: list[dict], ids: list[str], key: str, target: str, columns: dict, amounts: tuple, alt: str) -> None:
    """Shows one page of `rows`. The View button puts that row's id in st.session_state[target].

    When every row is in one currency, it goes in the headings of the `amounts` columns instead of its own column.
    """
    currencies = {row["Currency"] for row in rows if row["Currency"]}
    single = f" ({currencies.pop()})" if len(currencies) == 1 else ""
    columns = {**columns, **{a: st.column_config.NumberColumn(a + single, format="localized", width=105) for a in amounts},
               "Currency": None if single else st.column_config.TextColumn()}
    pages = max(1, -(-len(rows) // PAGE_SIZE))
    page_key = f"{key}_page"
    if st.session_state.get(page_key, 1) > pages:  # a filter made the list shorter
        st.session_state[page_key] = pages
    start = (st.session_state.get(page_key, 1) - 1) * PAGE_SIZE
    shown, shown_ids = rows[start:start + PAGE_SIZE], ids[start:start + PAGE_SIZE]
    action = st.column_config.ButtonColumn("Action", pinned=True, key=f"{key}_click", type="tertiary", on_click=_open,
                                           args=(f"{key}_click", target, shown_ids))
    st.dataframe([{"Action": "View", **row} for row in shown], hide_index=True, alt=alt,
                 column_config={**columns, "Action": action}, placeholder="–", key=f"{key}_table",
                 height="content")
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        last = start + len(shown)
        if pages > 1:
            st.caption(f"{start + 1 if shown else 0} to {last} of {len(rows)}")
        if pages > 1:
            st.pagination(pages, key=page_key, width=240)
