"""Data structures for invoices, purchase orders and vendors."""

from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict

DocumentType = Literal[
    "invoice",
    "proforma_invoice",
    "credit_note",
    "purchase_order",
    "quotation",
    "delivery_note",
    "statement",
    "other",
]


# --- What the model extracts. Every value is null when the document does not show it. ---


def _every_field_required(schema: dict) -> None:
    """The model must always answer every field, even those with a default for records saved before they existed."""
    schema["required"] = list(schema["properties"])
    for field in schema["properties"].values():
        field.pop("default", None)


class Extracted(BaseModel):
    model_config = ConfigDict(json_schema_extra=_every_field_required)


class LineItem(Extracted):
    description: Optional[str]
    product_code: Optional[str]
    quantity: Optional[float]
    unit: Optional[str]
    unit_price: Optional[float]
    line_total: Optional[float]
    po_number: Optional[str] = None  # only when the document says which PO this line is for


class TaxLine(Extracted):
    name: Optional[str]
    rate_percent: Optional[float]
    amount: Optional[float]


class Invoice(Extracted):
    document_type: DocumentType
    invoice_count: int
    invoice_start_pages: List[int] = []  # only when the file holds several invoices
    vendor_name: Optional[str]
    vendor_tax_id: Optional[str]
    invoice_number: Optional[str]
    invoice_date: Optional[str]  # YYYY-MM-DD
    due_date: Optional[str]  # YYYY-MM-DD
    currency: Optional[str]  # ISO 4217
    po_number: Optional[str]  # the first one, if there are several
    additional_po_numbers: List[str] = []
    line_items: List[LineItem]
    subtotal: Optional[float]
    discount: Optional[float]
    freight: Optional[float]
    other_charges: Optional[float]
    tax_lines: List[TaxLine]
    prices_include_tax: Optional[bool]
    total_amount: Optional[float]
    credited_invoice_numbers: List[str] = []  # on a credit note: the invoices it reduces
    bank_accounts: List[str] = []  # account numbers or IBANs to pay into
    unreadable_fields: List[str]
    notes: List[str]
    embedded_instructions: List[str] = []  # text addressed to an AI or automated system


# --- Reference data ---

# How a supplier stands for GST. Kept in the vendor record, because an invoice cannot show it: a missing GSTIN may mean
# "not registered" or only "left off".
GST_STATUSES = ("registered", "composition", "unregistered", "exempt", "overseas")


class Vendor(BaseModel):
    vendor_id: str
    name: str
    aliases: List[str] = []
    tax_id: str
    status: Literal["approved", "unapproved", "blocked"]
    bank_account: str = ""  # empty when none is on record
    # Empty means not recorded. A supplier with a GSTIN on record and no status counts as registered.
    gst_status: Literal["", "registered", "composition", "unregistered", "exempt", "overseas"] = ""


class POLine(BaseModel):
    product_code: str
    description: str
    quantity: float
    unit: str
    unit_price: float
    pack_unit: str = ""  # another unit the supplier may bill in, such as "box"
    pack_size: Optional[float] = None  # how many `unit` are in one `pack_unit`
    received_quantity: Optional[float] = None  # goods received so far; None when receipts are not tracked


class PurchaseOrder(BaseModel):
    po_number: str
    vendor_id: str
    po_date: str
    valid_until: str
    currency: str
    lines: List[POLine]
    subtotal: float
    freight_amount: float = 0.0  # agreed freight before tax, included in `total`
    tax_percent: float
    total: float
    tolerance_percent: float
    status: Literal["open", "closed", "cancelled", "on_hold"]
    previously_invoiced_amount: float = 0.0  # tax-inclusive, like `total`


class Check(BaseModel):
    name: str
    status: Literal["passed", "failed", "warning", "not_checked"]
    detail: str
    rejects: bool = False  # a failure that rejects the invoice instead of sending it to review
