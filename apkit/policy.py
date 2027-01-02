"""Company policy. These values are illustrative and meant to be changed."""

from decimal import Decimal
from enum import Enum

# Over-billing allowed against a PO before a human has to look.
TOLERANCE_PERCENT = Decimal("2")
# Absolute difference ignored in arithmetic checks, in invoice currency.
ROUNDING_TOLERANCE = Decimal("1.00")
# How alike two descriptions must be to count as the same item when there is no product code.
DESCRIPTION_SIMILARITY = 0.85

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_PAGES = 20

# Fields an invoice cannot be approved without.
MANDATORY_FIELDS = (
    "vendor_name",
    "invoice_number",
    "invoice_date",
    "currency",
    "total_amount",
    "line_items",
)

# Failed checks a reviewer cannot approve past. Failures that reject an invoice are never overridable.
REVIEW_CANNOT_OVERRIDE = {"mandatory_fields", "single_invoice", "vendor_status", "po_match", "currency",
                          "credit_match", "credit_amount"}


class Status(str, Enum):
    APPROVED = "approved"  # ready for an authorised approver, not paid
    PENDING_REVIEW = "pending_review"
    REJECTED = "rejected"
    REPLACED = "replaced"  # the supplier sent a corrected version, which has its own record
    PROCESSING_ERROR = "processing_error"  # technical failure, never a business rejection


NEXT_ACTION = {
    Status.APPROVED: "Send to an authorised approver.",
    Status.PENDING_REVIEW: "An accounts payable reviewer should resolve the failed checks.",
    Status.REJECTED: "Do not process. Tell the sender why.",
    Status.REPLACED: "Nothing to do here. Use the corrected invoice instead.",
    Status.PROCESSING_ERROR: "Fix the file or service problem, then upload again.",
}
