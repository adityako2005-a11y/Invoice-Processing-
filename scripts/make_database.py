"""Build data/procurement.db, a mock procurement database, from the sample spreadsheet.

Run from the project root:  python scripts/make_database.py
Replaces the database if it already exists.
"""

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apkit import refdata  # noqa: E402

DATABASE = ROOT / "data" / "procurement.db"

SCHEMA = """
CREATE TABLE vendors (
    vendor_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL,  -- JSON list of other names the supplier uses
    tax_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('approved', 'unapproved', 'blocked')),
    bank_account TEXT NOT NULL DEFAULT ''
);
CREATE TABLE purchase_orders (
    po_number TEXT PRIMARY KEY,
    vendor_id TEXT NOT NULL REFERENCES vendors,
    po_date TEXT NOT NULL,
    valid_until TEXT NOT NULL,
    currency TEXT NOT NULL,
    subtotal REAL NOT NULL,
    freight_amount REAL NOT NULL DEFAULT 0,
    tax_percent REAL NOT NULL,
    total REAL NOT NULL,
    tolerance_percent REAL NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'closed', 'cancelled', 'on_hold')),
    previously_invoiced_amount REAL NOT NULL DEFAULT 0
);
CREATE TABLE po_lines (
    po_number TEXT NOT NULL REFERENCES purchase_orders,
    line_no INTEGER NOT NULL,
    product_code TEXT NOT NULL,
    description TEXT NOT NULL,
    quantity REAL NOT NULL,
    unit TEXT NOT NULL,
    unit_price REAL NOT NULL,
    pack_unit TEXT NOT NULL DEFAULT '',
    pack_size REAL,
    received_quantity REAL,
    PRIMARY KEY (po_number, line_no)
);
"""


def insert(connection: sqlite3.Connection, table: str, row: dict) -> None:
    columns, marks = ", ".join(row), ", ".join("?" * len(row))
    connection.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(row.values()))


def main() -> None:
    vendors, orders = refdata.load_samples()
    DATABASE.unlink(missing_ok=True)
    with closing(sqlite3.connect(DATABASE)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA)
        for vendor in vendors:
            insert(connection, "vendors", {**vendor.model_dump(), "aliases": json.dumps(vendor.aliases)})
        for order in orders:
            insert(connection, "purchase_orders", order.model_dump(exclude={"lines"}))
            for number, line in enumerate(order.lines, 1):
                insert(connection, "po_lines", {"po_number": order.po_number, "line_no": number, **line.model_dump()})
        counts = {table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                  for table in ("vendors", "purchase_orders", "po_lines")}
    print(DATABASE, counts)


if __name__ == "__main__":
    main()
