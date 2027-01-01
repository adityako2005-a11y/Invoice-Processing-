"""Reads the live data for the pages."""

from pathlib import Path

import streamlit as st

from apkit import refdata, storage


def history() -> list[dict]:
    """Every finished run, newest first."""
    return storage.list_results(storage.DEFAULT_DB)


def orders():
    """Vendors and purchase orders. Raises OSError or ValueError if they cannot be read."""
    files = [refdata.DATA / "vendors.json", refdata.DATA / "purchase_orders.xlsx"]
    return _orders([(str(f), *_stamp(f)) for f in files], refdata.upload_stamp(), f"{refdata.UPLOADED} {refdata.STARTER}")


def _stamp(path: Path) -> tuple[int, int]:
    return (path.stat().st_mtime_ns, path.stat().st_size) if path.exists() else (0, 0)


@st.cache_data(max_entries=4, show_spinner=False)
def _orders(stamps, upload, place):  # the stamps change when a file does, so an edited spreadsheet is picked up at once
    return refdata.load()
