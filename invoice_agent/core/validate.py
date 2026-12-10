"""Steps 7 and 9: every check for one invoice, in one place. Plain code, no LLM.

What the invoice says (extraction, with a person's corrections on top) goes through the field checks, the
master-data match and the comparison with earlier invoices. The result is the invoice's status and, when
anything is wrong, a plain-words reason a person can act on.

    Not an invoice   the file is a logo, a list, anything that is not an invoice: closed, no flag
    Needs review     any problem, or a credit note or reminder (recorded, never sent for approval)
    New              nothing wrong: ready to be sent for approval
    Superseded       a revised version of the same invoice arrived while this one was still in review

Earlier invoices:
    same vendor and number, nothing changed         duplicate: flagged
    same vendor and number, something changed       revision: it replaces the earlier one when that is still
                                                    in review; otherwise flagged, saying what changed
    same vendor, total and date, another number     possible duplicate: flagged, nothing replaced

A rejected invoice is final and stands in nobody's way: a corrected version with the same number is checked
like any new invoice. Only an exact copy of it is still a duplicate.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Callable

from . import approval, checks, match

NEW, NEEDS_REVIEW, NOT_AN_INVOICE, SUPERSEDED = "New", "Needs review", "Not an invoice", "Superseded"
REJECTED = "Rejected"
UNREADABLE = "The file could not be read automatically: read it by hand"
COMPARED = {"invoice_date": "Invoice Date", "due_date": "Due Date", "currency": "Currency",
            "net_amount": "Net Amount", "tax_amount": "Tax", "total_amount": "Total", "iban": "Bank Account",
            "property_name": "Property Name"}
AMOUNTS = ("net_amount", "tax_amount", "total_amount")


def _shown(key: str, value) -> str:
    return "blank" if not value else f"{Decimal(value):,.2f}" if key in AMOUNTS else str(value)


def changes(old: dict, new: dict) -> str:
    """What differs between two versions of an invoice, in words: "Total 1,250.00 -> 1,190.00"."""
    return ", ".join(f"{label} {_shown(k, old[k])} -> {_shown(k, new[k])}" for k, label in COMPARED.items()
                     if _shown(k, old[k]) != _shown(k, new[k]))


def validate(fields: dict | None, vendors: list[dict], properties: list[dict],
             earlier: Callable[[str | None, str | None], list[dict]]) -> dict:
    """`fields`: what the invoice says, or None when every attempt to read the file failed.
    `earlier(duplicate_key, vendor_code)`: earlier invoices with that key or vendor, oldest first, each with
    id, status, duplicate_key and fields. `supersedes` in the result: the earlier invoice this one replaces."""
    result = {"status": NEEDS_REVIEW, "flag_reason": UNREADABLE, "vendor_code": None, "property_code": None,
              "due_date": None, "duplicate_key": None, "supersedes": None}
    if fields is None:
        return result
    if fields["document_type"] == "not_an_invoice":
        return result | {"status": NOT_AN_INVOICE, "flag_reason": None}

    said = fields
    fields, problems = checks.review(fields)
    if fields["document_type"] not in checks.NOT_FOR_APPROVAL:
        vendor_code, vendor_problems = match.match_vendor(fields, vendors)
        property_code, property_problems = match.match_property(fields, properties)
        problems += vendor_problems + property_problems
        if property_code and fields["total_amount"]:  # every approval level this total needs has an approver
            problems += approval.plan_for(Decimal(fields["total_amount"]), properties, property_code)[1]
        key = match.duplicate_key(fields, vendor_code)
        others = earlier(key, vendor_code) if key or vendor_code else []
        keyed = [o for o in others if key and o["duplicate_key"] == key]
        same = (next((o for o in keyed if o["status"] != REJECTED), None)
                or next((o for o in keyed if not changes(o["fields"], said)), None))
        alike = next((o for o in others if o["status"] != REJECTED and said["total_amount"] and said["invoice_date"]
                      and _shown("total_amount", o["fields"]["total_amount"]) == _shown("total_amount", said["total_amount"])
                      and o["fields"]["invoice_date"] == said["invoice_date"]), None)
        if same and not changes(same["fields"], said):
            problems.append(f"Duplicate of invoice {same['id']}: same vendor and invoice number")
        elif same and same["status"] == NEEDS_REVIEW:
            result["supersedes"] = same["id"]
        elif same:
            problems.append(f"Revised version of invoice {same['id']} ({same['status']}): "
                            f"{changes(same['fields'], said)}: a person decides which one stands")
        elif alike:
            problems.append(f"Possible duplicate of invoice {alike['id']}: same vendor, total and invoice date "
                            "under a different invoice number")
        result |= {"vendor_code": vendor_code, "property_code": property_code, "duplicate_key": key}
    return result | {"status": NEEDS_REVIEW if problems else NEW, "flag_reason": "; ".join(problems) or None,
                     "due_date": fields["due_date"]}
