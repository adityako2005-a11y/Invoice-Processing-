"""Create corrected invoices for edge cases 16 and 17, which both charge more than their purchase order.

Run from the project root:  python scripts/generate_corrections.py
They go into edge_pack/corrected_replies/. Process the original case and mark its vendor
email as sent before using its reply.
"""

from generate_edge_pack import PACK, bill, draw, of

FOLDER = PACK / "corrected_replies"
REPLIES = {
    # The pipes on PO-3010 are back to the agreed 980, so both purchase orders pass: approved, and case 16 is replaced
    "16a_corrected_price.pdf": bill("RFT", "RFT-416", [dict(l, po="PO-3009") for l in of(3009)] + [dict(l, po="PO-3010") for l in of(3010)],
                                    "PO-3009", more_pos=["PO-3010"]),
    # Only the price is put right: approved automatically, and case 17 is marked as replaced
    "17a_corrected_price.pdf": bill("SDS", "SDS-9117", of(3014), "PO-3014", due="2026-12-28"),
    # The price is right, but the bank account is not the supplier's: sent to a person
    "17b_corrected_price_new_bank.pdf": bill("SDS", "SDS-9117", of(3014), "PO-3014", due="2026-12-28", bank="91820000664410"),
}


if __name__ == "__main__":
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, reply in REPLIES.items():
        (FOLDER / name).write_bytes(draw(reply))
    print(f"{len(REPLIES)} PDFs in {FOLDER}")
