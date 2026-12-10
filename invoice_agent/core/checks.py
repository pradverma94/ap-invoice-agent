"""Step 7: plain-code checks on the extracted fields. No LLM here.

`review` takes the fields of one invoice and returns them (due date computed, a bad IBAN blanked) together
with the problems found, each a sentence a person can act on. Any problem means the invoice needs review.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

REQUIRED = {
    "vendor_name": "Vendor Name", "invoice_number": "Invoice Number", "invoice_date": "Invoice Date",
    "currency": "Currency", "net_amount": "Net Amount", "tax_amount": "Tax", "total_amount": "Total",
    "iban": "Bank Account",
}
NOT_FOR_APPROVAL = {
    "credit_note": "Credit note: recorded, not sent for approval",
    "reminder": "Payment reminder: recorded, not sent for approval",
}  # a file that is not an invoice at all never gets here: it is closed without a flag


def iban_ok(iban: str) -> bool:
    """ISO 13616 mod-97 check: move the first four characters to the end, letters become 10..35."""
    if not (15 <= len(iban) <= 34 and iban.isalnum() and iban.isascii()):
        return False
    return int("".join(str(int(c, 36)) for c in iban[4:] + iban[:4])) % 97 == 1


def review(fields: dict) -> tuple[dict, list[str]]:
    fields = dict(fields)
    problems = []

    bad_iban = fields["iban"] and not iban_ok(fields["iban"])
    if bad_iban:  # a misread bank account must never sit in the register looking valid
        problems.append(f"Bank Account {fields['iban']} failed the IBAN checksum and was left blank")
        fields["iban"] = None

    if fields["document_type"] in NOT_FOR_APPROVAL:
        return fields, [NOT_FOR_APPROVAL[fields["document_type"]], *problems]
    if fields["document_type"] is None:
        problems.append("Document type could not be read")

    for key, label in REQUIRED.items():
        if not fields[key] and not (key == "iban" and bad_iban):
            problems.append(f"{label} could not be read")
    if not (fields["property_name"] or fields["delivery_address"]):
        problems.append("Property Name could not be read")

    if not fields["due_date"]:
        try:
            due = date.fromisoformat(fields["invoice_date"]) + timedelta(days=fields["payment_terms_days"])
            fields["due_date"] = due.isoformat()
        except (TypeError, OverflowError):  # no invoice date, no terms, or terms too long to give a date
            problems.append("Due Date is not on the invoice and cannot be computed from payment terms")

    if fields["net_amount"] and fields["tax_amount"] and fields["total_amount"]:
        net, tax, total = (Decimal(fields[k]) for k in ("net_amount", "tax_amount", "total_amount"))
        if net + tax != total:
            problems.append(f"Total {total:,.2f} does not equal Net {net:,.2f} + Tax {tax:,.2f}")

    return fields, problems
