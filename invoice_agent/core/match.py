"""Step 7: match each invoice against the master data and look for duplicates. Plain code, no LLM.

Vendor: by bank account; the vendor name is only a fallback. Property: by name, else by address.
A match counts only when it is the single one; anything else is a problem for a person to resolve.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

from .checks import NOT_FOR_APPROVAL

VENDOR_FILE, VENDOR_COLUMNS = "vendor_master.csv", ("vendor_code", "vendor_name", "iban")
PROPERTY_FILE, PROPERTY_COLUMNS = "property_master.csv", ("property_code", "property_name", "address")


class MasterDataError(Exception):
    pass


def load(folder: str | Path, filename: str, columns: tuple[str, ...]) -> list[dict]:
    path = Path(folder) / filename
    if not path.is_file():
        raise MasterDataError(f"Master file not found: {path}")
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
    except UnicodeDecodeError as e:
        raise MasterDataError(f"{path} is not UTF-8 ({e}): save it as CSV UTF-8") from e
    missing = [c for c in columns if c not in (reader.fieldnames or ())]
    if missing:
        raise MasterDataError(f"{path} has no column {', '.join(missing)}")
    for row in rows:  # the code is written to the register and compared with it: no stray spaces
        row[columns[0]] = (row[columns[0]] or "").strip()
    return rows


def norm(text: str | None) -> str:
    """Compare text ignoring case, punctuation and spacing."""
    return " ".join(re.sub(r"[\W_]+", " ", (text or "").casefold()).split())


def _codes(rows: list[dict], code_column: str, column: str, value: str) -> list[str]:
    """Distinct codes of the master rows whose `column` equals `value` after normalising."""
    if not value:
        return []
    return sorted({r[code_column] for r in rows if norm(r[column]) == value})


def match_vendor(fields: dict, vendors: list[dict]) -> tuple[str | None, list[str]]:
    iban = norm(fields["iban"]).replace(" ", "")
    by_iban = sorted({v["vendor_code"] for v in vendors if iban and norm(v["iban"]).replace(" ", "") == iban})
    if len(by_iban) == 1:
        return by_iban[0], []
    if len(by_iban) > 1:
        return None, [f"Bank Account matches {len(by_iban)} vendors ({', '.join(by_iban)}): no single match"]

    by_name = _codes(vendors, "vendor_code", "vendor_name", norm(fields["vendor_name"]))
    if len(by_name) > 1:
        return None, [f"Vendor name matches {len(by_name)} vendors ({', '.join(by_name)}): no single match"]
    if not by_name:
        return None, ["Vendor not found in the vendor master by bank account or name"]
    if fields["iban"]:  # right name, unknown bank account: the classic bank-change fraud
        return by_name[0], [f"Bank Account {fields['iban']} is not on file for vendor {by_name[0]} "
                            "(matched by name only): confirm the bank details"]
    return by_name[0], []


def match_property(fields: dict, properties: list[dict]) -> tuple[str | None, list[str]]:
    # The invoice may print the name where we expect the address or the other way round: try both texts.
    texts = {norm(fields["property_name"]), norm(fields["delivery_address"])} - {""}
    found = (sorted({r["property_code"] for r in properties if norm(r["property_name"]) in texts})
             or sorted({r["property_code"] for r in properties if norm(r["address"]) in texts}))
    if len(found) == 1:
        return found[0], []
    if not found:
        return None, ["Property not found in the property master by name or address"]
    return None, [f"Property matches {len(found)} properties ({', '.join(found)}): no single match"]


def duplicate_key(fields: dict, vendor_code: str | None) -> str | None:
    """What makes two invoices the same one: vendor and invoice number. None when the document takes no part
    in the duplicate check: a credit note or reminder, or the vendor or number is missing."""
    vendor = vendor_code or norm(fields["vendor_name"])
    number = re.sub(r"[\W_]+", "", (fields["invoice_number"] or "").upper())
    if fields["document_type"] in NOT_FOR_APPROVAL or not (vendor and number):
        return None
    return f"{vendor}|{number}"
