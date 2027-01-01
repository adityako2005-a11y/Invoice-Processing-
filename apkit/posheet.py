"""Purchase orders as a spreadsheet (.xlsx or .csv): one row per PO line. The whole file is accepted or refused."""

import csv
import io
import math
import zipfile
from datetime import date, datetime
from typing import List

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .matching import normalise_name, normalise_ref
from .models import GST_STATUSES, POLine, PurchaseOrder, Vendor
from .policy import TOLERANCE_PERCENT

REQUIRED = ["po_number", "vendor_name", "po_date", "valid_until", "product_code", "description", "quantity",
            "unit_price"]
OPTIONAL = {"vendor_tax_id": "", "vendor_status": "", "vendor_gst_status": "", "vendor_bank_account": "", "currency": "INR", "tax_percent": "18",
            "tolerance_percent": str(TOLERANCE_PERCENT), "status": "open", "previously_invoiced_amount": "0",
            "freight_amount": "0", "unit": "unit", "pack_unit": "", "pack_size": "", "received_quantity": ""}
COLUMNS = ["po_number", "vendor_name", "vendor_tax_id", "vendor_status", "vendor_gst_status", "vendor_bank_account", "po_date", "valid_until",
           "currency", "status", "tax_percent", "tolerance_percent", "previously_invoiced_amount", "freight_amount",
           "product_code", "description", "quantity", "unit", "unit_price", "pack_unit", "pack_size", "received_quantity"]
# Columns that describe the whole PO, so they must agree on all of its rows.
HEADER = ["vendor_name", "po_date", "valid_until", "currency", "status", "tax_percent", "tolerance_percent",
          "previously_invoiced_amount", "freight_amount"]
MAX_ROWS = 5000


class SheetError(ValueError):
    """The file was refused. The message lists what to fix."""


def _number(text: str, column: str, minimum: float = 0) -> float:
    try:
        value = float(text.replace(",", ""))
    except ValueError:
        raise SheetError(f"{column} '{text}' is not a number") from None
    if not math.isfinite(value) or value < minimum:
        raise SheetError(f"{column} '{text}' must be {minimum:g} or more")
    return value


def _date(text: str, column: str) -> str:
    for layout in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):  # spreadsheets often rewrite dates day first
        try:
            return datetime.strptime(text, layout).date().isoformat()
        except ValueError:
            pass
    raise SheetError(f"{column} '{text}' is not a date (use YYYY-MM-DD)")


def _choice(text: str, column: str, allowed: tuple) -> str:
    value = text.lower().replace(" ", "_")
    if value not in allowed:
        raise SheetError(f"{column} '{text}' must be one of: {', '.join(allowed)}")
    return value


def _text(value) -> str:
    """A cell as typed text: whole numbers without '.0', dates as YYYY-MM-DD."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return f"{value:.15g}"
    return str(value).strip()


def _excel(content: bytes) -> list[list[str]]:
    """The first sheet. Formulas give their last saved result."""
    try:
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        rows = book.worksheets[0].iter_rows(max_row=MAX_ROWS + 2, max_col=60, values_only=True)
        return [[_text(value) for value in row] for row in rows]
    except (zipfile.BadZipFile, KeyError, IndexError, ValueError, TypeError, AttributeError, SyntaxError) as error:
        raise SheetError("This Excel file cannot be read. Save it again as .xlsx.") from error


def _csv(content: bytes) -> list[list[str]]:
    try:
        return [[_text(v) for v in row] for row in csv.reader(io.StringIO(content.decode("utf-8-sig"), newline=""))]
    except UnicodeDecodeError:
        raise SheetError("Save the file as .xlsx or 'CSV UTF-8' and upload it again.") from None
    except csv.Error as error:
        raise SheetError(f"This is not a readable CSV file: {error}") from None


def _rows(content: bytes) -> list[dict]:
    table = _excel(content) if content.startswith(b"PK") else _csv(content)
    columns = [c.lower().replace(" ", "_") for c in table[0]] if table else []
    missing = [c for c in REQUIRED if c not in columns]
    if missing:
        raise SheetError("Missing column(s): " + ", ".join(missing))
    if len(table) - 1 > MAX_ROWS:
        raise SheetError(f"The file has more than {MAX_ROWS} rows.")
    return [dict(zip(columns, row)) for row in table[1:]]


def parse(content: bytes, known: List[Vendor]) -> tuple[List[Vendor], List[PurchaseOrder]]:
    """Suppliers already on the vendor list keep their recorded details and status; the file cannot change them.

    The one exception is a GST status that was never recorded: the file may fill it in, but not replace it.
    """
    vendors = list(known)
    by_name = {normalise_name(n): v for v in vendors for n in [v.name, *v.aliases]}
    headers, lines, problems = {}, {}, []

    for number, raw in enumerate(_rows(content), 2):  # row 1 holds the column names
        row = {c: (raw.get(c) or "").strip() for c in COLUMNS}
        if not any(row.values()):
            continue
        row = {c: row[c] or OPTIONAL.get(c, "") for c in COLUMNS}
        try:
            empty = [c for c in REQUIRED if not row[c]]
            if empty:
                raise SheetError("empty " + ", ".join(empty))
            name = normalise_name(row["vendor_name"])
            if not name:
                raise SheetError(f"vendor_name '{row['vendor_name']}' has no letters or numbers")
            if name not in by_name:
                if not row["vendor_status"]:
                    raise SheetError(f"'{row['vendor_name']}' is a new supplier, so fill in vendor_status")
                vendor = Vendor(
                    vendor_id="CSV-" + name.replace(" ", "-"), name=row["vendor_name"], tax_id=row["vendor_tax_id"],
                    bank_account=row["vendor_bank_account"],
                    status=_choice(row["vendor_status"], "vendor_status", ("approved", "unapproved", "blocked")))
                vendors.append(vendor)
                by_name[name] = vendor
            if row["vendor_gst_status"]:
                gst = _choice(row["vendor_gst_status"], "vendor_gst_status", GST_STATUSES)
                vendor = by_name[name]
                if not vendor.gst_status:
                    filled = vendor.model_copy(update={"gst_status": gst})
                    vendors[vendors.index(vendor)] = filled
                    by_name.update({key: filled for key, value in by_name.items() if value is vendor})

            po_date, until = _date(row["po_date"], "po_date"), _date(row["valid_until"], "valid_until")
            if until < po_date:
                raise SheetError("valid_until is before po_date")
            header = dict(
                po_number=row["po_number"], vendor_id=by_name[name].vendor_id, po_date=po_date, valid_until=until,
                currency=row["currency"].upper(),
                status=_choice(row["status"], "status", ("open", "closed", "cancelled", "on_hold")),
                tax_percent=_number(row["tax_percent"], "tax_percent"),
                tolerance_percent=_number(row["tolerance_percent"], "tolerance_percent"),
                previously_invoiced_amount=_number(row["previously_invoiced_amount"], "previously_invoiced_amount"),
                freight_amount=_number(row["freight_amount"], "freight_amount"))
            if bool(row["pack_unit"]) != bool(row["pack_size"]):
                raise SheetError("fill in both pack_unit and pack_size, or neither")
            line = POLine(
                product_code=row["product_code"], description=row["description"], unit=row["unit"],
                quantity=_number(row["quantity"], "quantity", 0.000001),
                unit_price=_number(row["unit_price"], "unit_price", 0.000001),
                pack_unit=row["pack_unit"],
                pack_size=_number(row["pack_size"], "pack_size", 0.000001) if row["pack_size"] else None,
                received_quantity=(_number(row["received_quantity"], "received_quantity")
                                   if row["received_quantity"] else None))

            key = normalise_ref(row["po_number"])
            if not key:
                raise SheetError(f"po_number '{row['po_number']}' has no letters or numbers")
            first = headers.setdefault(key, header)
            differs = [c for c in HEADER if header.get(c, header["vendor_id"]) != first.get(c, first["vendor_id"])]
            if differs or header["po_number"] != first["po_number"]:
                raise SheetError(f"{row['po_number']} disagrees with its earlier row on "
                               f"{', '.join(differs) or 'po_number spelling'}")
            if any(normalise_ref(l.product_code) == normalise_ref(line.product_code) for l in lines.get(key, [])):
                raise SheetError(f"{row['po_number']} lists product_code {line.product_code} twice")
            lines.setdefault(key, []).append(line)
        except SheetError as error:
            problems.append(f"Row {number}: {error}")

    if problems:
        more = f" (and {len(problems) - 8} more)" if len(problems) > 8 else ""
        raise SheetError("; ".join(problems[:8]) + more)
    if not headers:
        raise SheetError("The file has no purchase orders.")

    orders = []
    for key, header in headers.items():
        subtotal = round(sum(l.quantity * l.unit_price for l in lines[key]), 2)
        orders.append(PurchaseOrder(**header, lines=lines[key], subtotal=subtotal,
                                    total=round((subtotal + header["freight_amount"]) * (1 + header["tax_percent"] / 100), 2)))
    return vendors, orders


def export(vendors: List[Vendor], orders: List[PurchaseOrder]) -> bytes:
    """An Excel workbook that `parse` reads back unchanged."""
    by_id = {v.vendor_id: v for v in vendors}
    book = Workbook()
    sheet = book.active
    sheet.title = "Purchase orders"
    sheet.append(COLUMNS)
    for order in orders:
        vendor = by_id[order.vendor_id]
        for line in order.lines:
            row = {**order.model_dump(), **line.model_dump(), "vendor_name": vendor.name,
                   "vendor_tax_id": vendor.tax_id, "vendor_status": vendor.status, "vendor_gst_status": vendor.gst_status,
                   "vendor_bank_account": vendor.bank_account}
            row.update({c: date.fromisoformat(row[c]) for c in ("po_date", "valid_until")})
            sheet.append([row[c] for c in COLUMNS])
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = "s"  # text starting with '=' must not become a formula
                elif isinstance(cell.value, date):
                    cell.number_format = "yyyy-mm-dd"
    for cell in sheet[1]:
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="0F4C5C")
    for number, column in enumerate(COLUMNS, 1):
        width = max(len(str(c.value or "")) for c in sheet[get_column_letter(number)])
        sheet.column_dimensions[get_column_letter(number)].width = min(width, 40) + 3
    sheet.freeze_panes = "B2"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
