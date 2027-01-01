"""Reads the live data for the pages."""

import time
from pathlib import Path

import streamlit as st

from apkit import refdata, storage

_KEPT = "_history"  # when the history was read, and the history
SHARED = 2  # seconds


def start() -> None:
    """Called when the app draws a page. The history is then read once, and everything on the page uses that."""
    st.session_state[_KEPT] = (0.0, None)


def refresh() -> None:
    """Called when a part of the page redraws by itself. Parts that do so at the same moment share one read."""
    kept = st.session_state.get(_KEPT)
    if kept and time.monotonic() - kept[0] > SHARED:
        start()


def history() -> list[dict]:
    """Every finished run, newest first. Shared within the page, so it must not be changed."""
    kept = st.session_state.get(_KEPT)
    if kept and kept[1] is not None:
        return kept[1]
    runs = storage.list_results(storage.DEFAULT_DB)
    if kept:
        st.session_state[_KEPT] = (time.monotonic(), runs)
    return runs


def orders():
    """Vendors and purchase orders. Raises OSError or ValueError if they cannot be read."""
    files = [refdata.DATA / "vendors.json", refdata.DATA / "purchase_orders.xlsx"]
    return _orders([(str(f), *_stamp(f)) for f in files], refdata.upload_stamp(), f"{refdata.UPLOADED} {refdata.STARTER}")


def _stamp(path: Path) -> tuple[int, int]:
    return (path.stat().st_mtime_ns, path.stat().st_size) if path.exists() else (0, 0)


@st.cache_data(max_entries=4, show_spinner=False)
def _orders(stamps, upload, place):  # the stamps change when a file does, so an edited spreadsheet is picked up at once
    return refdata.load()
