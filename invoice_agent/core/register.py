"""Steps 8 and 9: the Excel register, invoice_register.xlsx in the data folder: one row per invoice, for people.

The agent's record (SQLite) is the source of truth; the register is written from it at the end of every pass.
The columns are the ones the requirements list, in that order, plus a last column ID that ties a row to the
record. A row is added only when its ID is not in the sheet yet, so re-runs add nothing. A file that is not
an invoice (a logo, a spreadsheet) gets no row.

Two kinds of cells:
- what was read from the email and the invoice is written only while the cell is blank, so a person's entry
  is never overwritten;
- Status, Flag Reason, Due Date, the codes and the approval cells are the agent's and follow its record.

A person corrects a flagged invoice here: `edits` finds the cells of flagged rows that no longer say what the
record says, and the run stores them as corrections and checks the invoice again. A later email in the Gmail
thread of a flagged invoice is named in its Flag Reason; nothing in that email is applied automatically.

Cells are found by the name in the header row, never by position, so a column a person inserts or moves is
left alone. A register that cannot be read, or that lacks one of the agent's columns, stops the pass.
While a person has the register open in Excel the agent does not write it, so their unsaved work is never
replaced; the rows are written by the first pass after they close it.
"""
from __future__ import annotations

import os
import re
import sqlite3
import zipfile
import zlib
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from openpyxl import Workbook, load_workbook

from . import approval, checks, store, validate

FILENAME = "invoice_register.xlsx"
READ = ["Received At", "Sender Email", "Email Subject", "Vendor Name", "Invoice Number", "Invoice Date",
        "Currency", "Net Amount", "Tax", "Total", "Bank Account", "Property Name", "Document Link"]
AGENTS = ["Due Date", "Vendor Code", "Property Code", "Current Approver", "Approval Levels", "Status",
          "Flag Reason", "Reminders Sent"]
EDITABLE = {"Vendor Name": "vendor_name", "Invoice Number": "invoice_number", "Invoice Date": "invoice_date",
            "Currency": "currency", "Net Amount": "net_amount", "Tax": "tax_amount", "Total": "total_amount",
            "Bank Account": "iban", "Property Name": "property_name", "Due Date": "due_date"}
COLUMNS = [
    "Received At", "Sender Email", "Email Subject",
    "Vendor Name", "Invoice Number", "Invoice Date", "Currency", "Net Amount", "Tax", "Total", "Bank Account",
    "Property Name", "Due Date", "Vendor Code", "Property Code", "Current Approver", "Approval Levels",
    "Status", "Flag Reason", "Reminders Sent", "Last Updated", "Document Link",
    "ID",
]
NO_ATTACHMENT = "Invoice email without an attachment: there is no file to read"


class RegisterError(Exception):
    pass


class RegisterOpen(RegisterError):
    """A person has the register open in Excel. Nothing is wrong and nothing was written."""


def _when(moment: str | datetime) -> str:
    moment = datetime.fromisoformat(moment) if isinstance(moment, str) else moment
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def rows(db: sqlite3.Connection, properties: list[dict]) -> dict[str, dict]:
    """What the record says each register row should hold: {ID: {column: value}}."""
    approver = {(p["property_code"], n): (p.get(f"l{n}_approver") or "").strip().lower() or None
                for p in properties for n in (1, 2, 3)}
    threads = {}  # Gmail thread -> its emails, oldest first
    for e in db.execute("SELECT * FROM emails ORDER BY received_at"):
        threads.setdefault(e["thread_id"], []).append(e)
    with_files = {g for (g,) in db.execute("SELECT DISTINCT gmail_id FROM invoices")}
    out = {}
    for r in db.execute(
            "SELECT i.id, i.gmail_id, i.document, e.thread_id, e.received_at, e.sender, e.subject, s.* "
            "FROM invoices i JOIN emails e USING (gmail_id) JOIN statuses s ON s.invoice_id = i.id "
            "WHERE s.status != ? ORDER BY i.id", (validate.NOT_AN_INVOICE,)).fetchall():
        f = store.fields(db, r["id"]) or {}
        replies = [f'Reply received {_when(e["received_at"])}: see email "{e["subject"]}"'
                   for e in threads[r["thread_id"]]
                   if r["status"] == validate.NEEDS_REVIEW and e["received_at"] > r["received_at"]]
        amount = {k: float(f[k]) if f.get(k) else None for k in ("net_amount", "tax_amount", "total_amount")}
        new = r["status"] == validate.NEW or r["status"].startswith("Pending")  # these wait for an approver
        planned = new or r["status"] in ("Approved", "Rejected", "Timed out")
        asked = store.last_level(db, r["id"])
        level = int(r["status"][-1]) if r["status"].startswith("Pending") else 1
        out[str(r["id"])] = {
            "Received At": _when(r["received_at"]), "Sender Email": r["sender"], "Email Subject": r["subject"],
            "Vendor Name": f.get("vendor_name"), "Invoice Number": f.get("invoice_number"),
            "Invoice Date": f.get("invoice_date"), "Currency": f.get("currency"),
            "Net Amount": amount["net_amount"], "Tax": amount["tax_amount"], "Total": amount["total_amount"],
            # A bank account that fails its checksum never sits in the register looking valid.
            "Bank Account": f.get("iban") if f.get("iban") and checks.iban_ok(f["iban"]) else None,
            "Property Name": f.get("property_name") or f.get("delivery_address"),
            "Due Date": r["due_date"], "Document Link": r["document"],
            "Vendor Code": r["vendor_code"], "Property Code": r["property_code"],
            "Current Approver": approver.get((r["property_code"], level)) if new else None,
            "Approval Levels": approval.levels(Decimal(f["total_amount"])) if planned else None,
            "Status": r["status"], "Flag Reason": "; ".join([r["flag_reason"] or "", *replies]).strip("; ") or None,
            "Reminders Sent": store.reminders(db, r["id"], asked) if asked else 0,
        }
    for r in db.execute("SELECT * FROM emails e WHERE is_invoice AND NOT EXISTS "
                        "(SELECT 1 FROM invoices i WHERE i.gmail_id = e.gmail_id) ORDER BY received_at"):
        if any(e["gmail_id"] in with_files for e in threads[r["thread_id"]]):
            continue  # a reply about an invoice that has its own row: named there, no row of its own
        out[f"email {r['gmail_id']}"] = {
            "Received At": _when(r["received_at"]), "Sender Email": r["sender"], "Email Subject": r["subject"],
            "Status": validate.NEEDS_REVIEW, "Flag Reason": NO_ATTACHMENT, "Reminders Sent": 0}
    return out


def _open(path: Path):
    """(workbook, sheet, {column name: column number}) of the register as a person left it."""
    try:
        wb = load_workbook(path)
    except (zipfile.BadZipFile, zlib.error, KeyError, OSError) as e:  # half-saved, damaged, or not a workbook
        raise RegisterError(f"{path} cannot be read ({e}): close it in Excel or restore it, then run again") from e
    # The agent's own sheet, whichever sheet a person left in front; a renamed one is found in front.
    ws = wb["Invoices"] if "Invoices" in wb.sheetnames else wb.active
    header = [cell.value for cell in ws[1]]
    wrong = [name for name in COLUMNS if header.count(name) != 1]
    if wrong:
        raise RegisterError(f"{path} must have exactly one column named {', '.join(wrong)}: "
                            "restore the header row, then run again")
    return wb, ws, {name: header.index(name) + 1 for name in COLUMNS}


def sync(db: sqlite3.Connection, data_dir: str | Path, properties: list[dict], now: datetime) -> tuple[int, int]:
    """Make the register say what the record says. `now` is in UTC. Returns (rows added, rows changed)."""
    path = Path(data_dir) / FILENAME
    wanted = rows(db, properties)
    if path.exists():
        wb, ws, columns = _open(path)
    elif not wanted:
        return 0, 0  # no invoice has arrived yet
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "Invoices"
        ws.append(COLUMNS)
        columns = {name: n for n, name in enumerate(COLUMNS, start=1)}

    at = {str(ws.cell(row=r, column=columns["ID"]).value): r for r in range(2, ws.max_row + 1)}
    added = changed = 0
    for row_id, values in wanted.items():
        row = at.get(row_id)
        if row is None:
            row = ws.max_row + 1
            _write(ws.cell(row=row, column=columns["ID"]), row_id)
            added += 1
        differs = False
        for name, value in values.items():
            cell = ws.cell(row=row, column=columns[name])
            if name in READ and cell.value is not None:
                continue  # a person's entry, or an earlier pass's: never overwritten
            if cell.value != value:
                _write(cell, value)
                differs = True
                if name == "Document Link":
                    # Relative to the workbook, so the link still works when the data folder is moved as a whole.
                    cell.hyperlink = value
        if differs:
            _write(ws.cell(row=row, column=columns["Last Updated"]), _when(now))
            changed += row_id in at
    if added or changed:
        if path.with_name(f"~${FILENAME}").exists():  # the owner file Excel keeps beside an open workbook
            raise RegisterOpen(f"{path} is open in Excel: {added + changed} rows are waiting, and will be "
                               "written by the first pass after you close it")
        _save(wb, path)
    return added, changed


# An amount as people type it: 4998, 4998.00, 4998,00, 4,998.00 or 4.998,00. Groups of three digits are
# thousands; one or two digits after the last separator are the decimals.
AMOUNT = re.compile(r"(-?)(\d{1,3}(?:([.,])\d{3})(?:\3\d{3})*|\d+)(?:([.,])(\d{1,2}))?")


def _amount(cell) -> str | None:
    """An amount cell as the record stores it ("4998.00"). None when it is not clearly one amount."""
    if isinstance(cell, (int, float)) and not isinstance(cell, bool):
        return f"{Decimal(str(cell)):.2f}" if Decimal(str(cell)).is_finite() else None
    found = AMOUNT.fullmatch("".join(str(cell).split()))
    if not found or (found[3] and found[3] == found[4]):  # 1.234.56: the same sign cannot be both
        return None
    return f"{found[1]}{re.sub('[.,]', '', found[2])}.{(found[5] or '0').ljust(2, '0')}"


def _typed(key: str, cell) -> str | None:
    """A cell a person typed, as the record stores that field. None when it cannot be used."""
    try:
        if key in validate.AMOUNTS:
            return _amount(cell)
        if key in ("invoice_date", "due_date"):
            return cell.date().isoformat() if isinstance(cell, datetime) else date.fromisoformat(str(cell).strip()).isoformat()
    except (InvalidOperation, ValueError):
        return None
    # One line of text: a line break typed in a cell would otherwise end up in an email subject.
    return " ".join(str(int(cell) if isinstance(cell, float) and cell.is_integer() else cell).split()) or None


def edits(db: sqlite3.Connection, data_dir: str | Path) -> dict[int, dict]:
    """What a person changed in the register on invoices that need review: {invoice id: {field: value}}.
    Only a filled cell that differs from the record counts. Due Date counts only while the record has none."""
    out = {}
    for row_id, row in read(data_dir).items():
        s = store.status(db, int(row_id)) if row_id.isdigit() else None
        if s is None or s["status"] != validate.NEEDS_REVIEW:
            continue
        f = store.fields(db, s["invoice_id"]) or dict.fromkeys(store.FIELDS)
        has = f | {"property_name": f["property_name"] or f["delivery_address"], "due_date": s["due_date"]}
        changed = {}
        for column, key in EDITABLE.items():
            value = None if row[column] is None else _typed(key, row[column])
            if value is None or (key == "due_date" and has[key]):
                continue
            same = Decimal(has[key]) == Decimal(value) if key in validate.AMOUNTS and has[key] else has[key] == value
            if not same:
                changed[key] = value
        if changed:
            out[s["invoice_id"]] = changed
    return out


def read(data_dir: str | Path) -> dict[str, dict]:
    """The register as it is now: {ID: {column: cell value}}. Empty when the file does not exist."""
    path = Path(data_dir) / FILENAME
    if not path.exists():
        return {}
    _, ws, columns = _open(path)
    return {str(row[columns["ID"] - 1]): {name: row[n - 1] for name, n in columns.items()}
            for row in ws.iter_rows(min_row=2, values_only=True)}


def _write(cell, value) -> None:
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"  # always text: a value starting with "=" must not become a formula
    elif isinstance(value, float):
        cell.number_format = "#,##0.00"


def _save(wb, path: Path) -> None:
    tmp = path.with_suffix(".tmp")
    wb.save(tmp)
    os.replace(tmp, path)  # the register is never left half-written
