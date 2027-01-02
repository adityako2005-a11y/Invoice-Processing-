"""Settings that people change in the app. Kept in the database, so every copy of the app that shares it agrees."""

import json
import re

from pydantic import BaseModel, Field

from .database import Database, connect
from .policy import TOLERANCE_PERCENT


class Rules(BaseModel):
    """Company rules on top of the fixed checks."""
    # How far above the PO a price or amount may be. Applies to every PO, whatever its spreadsheet says.
    tolerance_percent: float = Field(float(TOLERANCE_PERCENT), ge=0, le=100)
    approval_limit: float = Field(0.0, ge=0)  # from this total up, a person always decides; 0 is off
    require_po_number: bool = False  # an invoice that names no PO goes to review, even if one fits
    payment_days: int = Field(30, ge=0, le=365)  # due this long after the invoice date if no due date is printed; 0 leaves it blank
    # Settings saved by earlier versions may still hold "tax_id_from". It is ignored: GST decides now, not the amount.


def read(name: str, default, db: Database):
    with connect(db) as connection:
        rows = connection.execute("SELECT value FROM mail_settings WHERE name = ?", (name,)).fetchall()
    return json.loads(rows[0]["value"]) if rows else default


def write(name: str, value, db: Database) -> None:
    with connect(db) as connection:
        connection.execute("INSERT INTO mail_settings VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                           (name, json.dumps(value)))


def load(db: Database) -> Rules:
    return Rules(**read("rules", {}, db))


def save(rules: Rules, db: Database) -> None:
    write("rules", rules.model_dump(), db)


def send_from(db: Database) -> str:
    """The Gmail account that vendor emails are written in, or "" for whichever one the browser opens."""
    return read("send_from", "", db)


def set_send_from(address: str, db: Database) -> None:
    address = address.strip().lower()
    if address and not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>.]+", address):
        raise ValueError(f"'{address}' is not an email address.")
    write("send_from", address, db)
