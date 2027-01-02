"""The frame around every page: sidebar, header and passcode."""

import hmac
import os
from html import escape

import streamlit as st

from apkit import inbox, storage

from . import data, insight, jobs
from .text import plain

PROCESS, QUEUE, INVOICES, ORDERS, SUPPLIERS, DASHBOARD, SETTINGS = (f"app_pages/{name}.py" for name in (
    "process", "review_queue", "invoices", "orders", "suppliers", "dashboard", "settings"))


ICONS = {"Invoice Intake": "upload_file", "Review Queue": "fact_check", "Invoices": "description",
         "Purchase Orders": "receipt_long", "Suppliers": "storefront", "Dashboard": "monitoring", "Settings": "settings"}


def pages() -> dict[str, list]:
    """The work first, in the order an invoice moves, then the records, then the oversight."""
    def page(path: str, title: str, **options):
        return st.Page(path, title=title, icon=f":material/{ICONS[title]}:", **options)
    return {
        "Work": [page(PROCESS, "Invoice Intake", default=True), page(QUEUE, "Review Queue")],
        "Records": [page(INVOICES, "Invoices"), page(ORDERS, "Purchase Orders"), page(SUPPLIERS, "Suppliers")],
        "Manage": [page(DASHBOARD, "Dashboard"), page(SETTINGS, "Settings")],
    }


def services() -> dict[str, tuple[bool, str]]:
    """What can be known without a paid call: whether a key is set, and whether the PO spreadsheet reads."""
    keyed = bool(os.environ.get("ANTHROPIC_API_KEY"))
    try:
        data.orders()
        orders = (True, "PO spreadsheet connected")
    except (OSError, ValueError):
        orders = (False, "PO spreadsheet cannot be read")
    return {"ai": (keyed, "AI extraction configured" if keyed else "AI extraction: no API key set"), "orders": orders}


def service_pills() -> str:
    return '<div class="services">' + "".join(
        f'<span class="{"up" if ok else "down"}"><i aria-hidden="true"></i>{escape(text)}</span>'
        for ok, text in services().values()) + "</div>"


def sidebar(sections: dict[str, list], current) -> None:
    mail = inbox.emails(storage.DEFAULT_DB)
    counts = {"Review Queue": len(insight.waiting(data.history())),
              "Invoice Intake": len(inbox.held(mail)) + len(inbox.with_state(mail, "failed", "unopened"))}
    with st.sidebar:
        st.html('<div class="brand"><span class="logo"><span class="ico brandmark" aria-hidden="true"></span></span>'
                "<div><b>Invoice Intelligence</b><small>Invoice Processing Automation</small></div></div>")
        for section, items in sections.items():
            with st.container(key=f"nav_{section.lower()}", gap="xxsmall"):
                st.html(f'<div class="section">{section}</div>')
                for page in items:
                    count = f" :orange-badge[{counts[page.title]}]" if counts.get(page.title) else ""
                    # Streamlit does not mark the current link, so its container's key does.
                    with st.container(key=f"nav{'on' if page.title == current.title else ''}_{page.url_path or 'home'}"):
                        st.page_link(page, label=page.title + count, width="stretch")
        if job := jobs.current():
            st.html(f'<div class="working"><i aria-hidden="true"></i>Analysing {escape(job["name"])}</div>')

def header(section: str, title: str, subtitle: str, trail: str | None = None, leaf: str | None = None, tags: str = ""):
    """Where the page sits, its title and description. Returns the slot on the right for the page's main action."""
    with st.container(key="page_header"):
        left, right = st.columns([4, 3], vertical_alignment="center")
        steps = [section] + ([title] if trail else []) + ([leaf] if leaf else [])
        left.html('<nav class="crumbs" aria-label="Breadcrumb">' + '<span aria-hidden="true">/</span>'.join(
            f"<span>{escape(s)}</span>" for s in steps) + "</nav>")
        with left.container(key="titlerow", horizontal=True, vertical_alignment="center", gap="small"):
            st.title(plain(trail) if trail else title, anchor=False, width="content")
            if tags:
                st.html(tags, width="content")
        left.html(f'<p class="subtitle">{escape(subtitle)}</p>')
    return right.container(horizontal=True, horizontal_alignment="right")


def toast() -> None:
    message = st.session_state.pop("flash", None)
    if message and not st.session_state.get("reveal"):  # the page is about to show that result itself
        st.toast(plain(message), icon=":material/info:")


def passcode_gate(passcode: str | None) -> None:
    """Stops the script until the shared passcode is entered."""
    if not passcode or st.session_state.get("unlocked"):
        return
    with st.columns([1, 1.1, 1])[1], st.container(key="gate", border=True):
        st.subheader("Invoice Intelligence", anchor=False)
        st.caption("Invoice Processing Automation")
        entered = st.text_input("Passcode", type="password")
        if entered and not hmac.compare_digest(entered.encode(), passcode.encode()):
            st.error("That passcode is not correct.")
    if not hmac.compare_digest(entered.encode(), passcode.encode()):
        st.stop()
    st.session_state["unlocked"] = True
    st.rerun()
