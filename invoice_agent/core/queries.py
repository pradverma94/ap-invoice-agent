"""Read-only queries over the record, shared by the chat tools and the web API.

Filtering, counting, summing and paging are done by the database, never by loading every invoice into
memory, so a list request costs one page however many invoices there are. Pages are cut by invoice ID
(keyset paging): asking for the next page never re-reads the pages before it.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal

MAX_PAGE_SIZE = 200


def _field(name: str) -> str:
    """One invoice field as SQL: a person's correction when there is one, else what extraction read."""
    return f"COALESCE(json_extract(c.fields, '$.{name}'), json_extract(x.fields, '$.{name}'))"


# One row per invoice (files that are not invoices are left out). For an invoice that is waiting for an
# approver: who (waiting_on) and since when (waiting_since), from the request sent for its current level.
INVOICE_ROWS = f"""
    SELECT s.invoice_id AS id, s.status, s.flag_reason, s.vendor_code, s.property_code, s.due_date,
           s.updated_at, e.received_at, request.recipient AS waiting_on, request.sent_at AS waiting_since,
           {_field('document_type')} AS document_type,
           {_field('vendor_name')} AS vendor_name,
           {_field('invoice_number')} AS invoice_number,
           {_field('invoice_date')} AS invoice_date,
           {_field('currency')} AS currency,
           {_field('total_amount')} AS total_amount,
           COALESCE({_field('property_name')}, json_extract(x.fields, '$.delivery_address')) AS property_name
    FROM statuses s
    JOIN invoices i ON i.id = s.invoice_id
    JOIN emails e ON e.gmail_id = i.gmail_id
    LEFT JOIN extractions x ON x.invoice_id = s.invoice_id
    LEFT JOIN corrections c ON c.invoice_id = s.invoice_id
    LEFT JOIN outbox request ON s.status LIKE 'Pending L_'
                            AND request.reference = 'AP-' || s.invoice_id || '-' || substr(s.status, 9)
    WHERE s.status != 'Not an invoice'"""


@dataclass(frozen=True)
class InvoiceFilter:
    """Every filter given must match. Text filters match part of the value, ignoring case."""
    status: str | None = None
    vendor: str | None = None           # part of the vendor name, or the vendor code
    property: str | None = None         # part of the property name, or the property code
    invoice_number: str | None = None
    min_total: float | None = None
    max_total: float | None = None

    def where(self) -> tuple[str, list]:
        """(SQL conditions joined by AND, their parameters)."""
        conditions, parameters = ["1 = 1"], []

        def contains(columns: tuple[str, ...], text: str) -> None:
            pattern = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            conditions.append("(" + " OR ".join(f"{column} LIKE ? ESCAPE '\\'" for column in columns) + ")")
            parameters.extend([pattern] * len(columns))

        if self.status:
            conditions.append("status = ? COLLATE NOCASE")
            parameters.append(self.status)
        if self.vendor:
            contains(("vendor_name", "vendor_code"), self.vendor)
        if self.property:
            contains(("property_name", "property_code"), self.property)
        if self.invoice_number:
            contains(("invoice_number",), self.invoice_number)
        if self.min_total is not None:
            conditions.append("CAST(total_amount AS REAL) >= ?")
            parameters.append(self.min_total)
        if self.max_total is not None:
            conditions.append("CAST(total_amount AS REAL) <= ?")
            parameters.append(self.max_total)
        return " AND ".join(conditions), parameters


def invoice_page(db: sqlite3.Connection, invoice_filter: InvoiceFilter = InvoiceFilter(), page_size: int = 50,
                 before_id: int | None = None) -> tuple[list[dict], int | None]:
    """(one page of invoices, newest first; the `before_id` that fetches the next page, or None at the end)."""
    page_size = max(1, min(page_size, MAX_PAGE_SIZE))
    conditions, parameters = invoice_filter.where()
    if before_id is not None:
        conditions += " AND id < ?"
        parameters.append(before_id)
    rows = db.execute(f"SELECT * FROM ({INVOICE_ROWS}) WHERE {conditions} ORDER BY id DESC LIMIT ?",
                      [*parameters, page_size + 1]).fetchall()  # one extra row says whether a next page exists
    invoices = [dict(row) for row in rows[:page_size]]
    return invoices, invoices[-1]["id"] if len(rows) > page_size else None


def invoice_count(db: sqlite3.Connection, invoice_filter: InvoiceFilter = InvoiceFilter()) -> int:
    conditions, parameters = invoice_filter.where()
    return db.execute(f"SELECT count(*) FROM ({INVOICE_ROWS}) WHERE {conditions}", parameters).fetchone()[0]


def status_summary(db: sqlite3.Connection) -> dict:
    """{"invoices": n, "by_status": {status: {"count": n, "totals": {currency: "1234.50"}}}}.
    Totals are added up in whole cents, so they are exact. Credit notes and payment reminders are counted
    but their amounts are left out of the totals: a total is money on invoices."""
    by_status: dict[str, dict] = {}
    rows = db.execute(
        f"SELECT status, currency, count(*) AS invoice_count, "
        f"sum(CASE WHEN document_type IN ('credit_note', 'reminder') THEN NULL "
        f"ELSE CAST(round(CAST(total_amount AS REAL) * 100) AS INTEGER) END) AS total_cents "
        f"FROM ({INVOICE_ROWS}) GROUP BY status, currency")
    for row in rows:
        entry = by_status.setdefault(row["status"], {"count": 0, "totals": {}})
        entry["count"] += row["invoice_count"]
        if row["total_cents"] is not None:
            entry["totals"][row["currency"] or "no currency"] = f"{Decimal(row['total_cents']) / 100:.2f}"
    return {"invoices": sum(entry["count"] for entry in by_status.values()), "by_status": by_status}
