"""Load the vendor master and purchase orders: an uploaded spreadsheet if there is one, else the one the app comes with."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import List

from . import posheet, storage
from .database import delete_file, get_file, is_postgres, list_files, put_file
from .models import PurchaseOrder, Vendor

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
UPLOADED = ROOT / "uploaded_purchase_orders"  # .xlsx or .csv content
STARTER = ROOT / "edge_pack" / "purchase_orders.xlsx"  # in use until one is uploaded. None means the samples in data/
KIND = "purchase_orders"  # how the uploaded file is filed in PostgreSQL


def load_samples(folder: Path = DATA) -> tuple[List[Vendor], List[PurchaseOrder]]:
    """Raises OSError or ValueError if the data is missing or inconsistent."""
    vendors = [Vendor(**v) for v in json.loads((folder / "vendors.json").read_text(encoding="utf-8"))]
    return posheet.parse((folder / "purchase_orders.xlsx").read_bytes(), vendors)


def _shared() -> str | None:
    """The PostgreSQL address, if the app uses one. The uploaded spreadsheet is then kept there, not on disk."""
    return storage.DEFAULT_DB if is_postgres(storage.DEFAULT_DB) else None


def upload_stamp() -> str | None:
    """Changes whenever a new spreadsheet is uploaded. None while the sample one is in use."""
    if db := _shared():
        return list_files(db, KIND).get(KIND)
    return f"{UPLOADED.stat().st_mtime_ns} {UPLOADED.stat().st_size}" if UPLOADED.exists() else None


def load() -> tuple[List[Vendor], List[PurchaseOrder]]:
    """The data invoices are checked against."""
    vendors, orders = load_samples()
    if db := _shared():
        content = get_file(db, KIND, KIND)
    else:
        content = UPLOADED.read_bytes() if UPLOADED.exists() else None
    if content is None and STARTER:
        content = STARTER.read_bytes()
    return (vendors, orders) if content is None else posheet.parse(content, vendors)


def use_file(content: bytes) -> None:
    """Replace the purchase orders. Raises posheet.SheetError and changes nothing if the file has problems."""
    posheet.parse(content, load_samples()[0])
    if db := _shared():
        return put_file(db, KIND, KIND, content, datetime.now(timezone.utc).isoformat())
    temporary = UPLOADED.with_suffix(".tmp")
    temporary.write_bytes(content)
    temporary.replace(UPLOADED)  # never leaves a half-written file


def use_samples() -> None:
    if db := _shared():
        return delete_file(db, KIND, KIND)
    UPLOADED.unlink(missing_ok=True)
