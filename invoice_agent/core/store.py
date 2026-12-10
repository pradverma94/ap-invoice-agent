"""The agent's record, one SQLite file. An email is in it once it has been decided, keyed by Gmail's id, so
it is never decided twice. "Not invoice" emails are kept too, with the probability, so a person can see what
was left out. An email whose decision failed is not recorded and is tried again on the next run.
An invoice email's attachments (one row each in `invoices`, whatever the file type) are written together with
the email, so the record never holds an email without them.
What extraction read from an attachment is stored once, in `extractions`; a file that fails MAX_ATTEMPTS
times is not tried again. Where an attachment stands (its status, flag reason and matched codes) is in
`statuses`; an attachment without a row there still has work to do. What a person corrected in the register
is in `corrections` and always wins over what extraction read. Every email the agent sends is in `outbox`
under its reference, written before the send and completed after it, so nothing is sent twice. Every reply
to an approval request the agent has dealt with is in `replies`, so none is dealt with twice.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .decide import Decision
from .gmail import Email

FILE = "agent.db"
MAX_ATTEMPTS = 3  # failed readings of one attachment before it is left for a person
FIELDS = ("vendor_name", "invoice_number", "invoice_date", "due_date", "payment_terms_days", "currency",
          "net_amount", "tax_amount", "total_amount", "iban", "property_name", "delivery_address", "document_type")


def connect(folder: str | Path) -> sqlite3.Connection:
    Path(folder).mkdir(parents=True, exist_ok=True)
    # The graph runs its nodes on a worker thread, one at a time, so the connection is not tied to a thread.
    db = sqlite3.connect(Path(folder) / FILE, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS emails (
        gmail_id    TEXT PRIMARY KEY,
        thread_id   TEXT NOT NULL,
        sender      TEXT NOT NULL,
        subject     TEXT NOT NULL,
        received_at TEXT NOT NULL,
        is_invoice  INTEGER NOT NULL,
        probability REAL,
        decided_at  TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS invoices (
        id           INTEGER PRIMARY KEY,
        gmail_id     TEXT NOT NULL REFERENCES emails(gmail_id),
        filename     TEXT NOT NULL,
        content_type TEXT NOT NULL,
        sha256       TEXT NOT NULL,
        document     TEXT NOT NULL)""")  # the saved original, relative to the data folder
    db.execute("""CREATE TABLE IF NOT EXISTS extractions (
        invoice_id INTEGER PRIMARY KEY REFERENCES invoices(id),
        attempts   INTEGER NOT NULL DEFAULT 0,
        fields     TEXT,
        error      TEXT)""")  # fields: JSON once read; error: why the last attempt failed
    db.execute("""CREATE TABLE IF NOT EXISTS statuses (
        invoice_id    INTEGER PRIMARY KEY REFERENCES invoices(id),
        status        TEXT NOT NULL,
        flag_reason   TEXT,
        vendor_code   TEXT,
        property_code TEXT,
        due_date      TEXT,
        duplicate_key TEXT,
        updated_at    TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS statuses_by_status ON statuses (status, invoice_id)")
    db.execute("""CREATE TABLE IF NOT EXISTS corrections (
        invoice_id INTEGER PRIMARY KEY REFERENCES invoices(id),
        fields     TEXT NOT NULL)""")  # JSON: only the fields a person changed
    db.execute("""CREATE TABLE IF NOT EXISTS outbox (
        reference  TEXT PRIMARY KEY,
        invoice_id INTEGER NOT NULL REFERENCES invoices(id),
        recipient  TEXT NOT NULL,
        subject    TEXT NOT NULL,
        gmail_id   TEXT,
        thread_id  TEXT,
        sent_at    TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS replies (
        gmail_id    TEXT PRIMARY KEY,
        invoice_id  INTEGER NOT NULL REFERENCES invoices(id),
        level       INTEGER NOT NULL,
        sender      TEXT NOT NULL,
        received_at TEXT NOT NULL,
        text        TEXT NOT NULL,
        answer      TEXT NOT NULL,
        reason      TEXT)""")  # answer: approve, reject, question, unclear, late (after time-out); ignored: not_approver, other
    #  outbox.reference: AP-3-L1 (approval request), AP-8-REVIEW (alert); sent_at NULL: not confirmed
    return db


def seen(db: sqlite3.Connection, gmail_id: str) -> bool:
    """In the record already, or one of the agent's own emails: either way, not taken in again."""
    return db.execute("SELECT 1 FROM emails WHERE gmail_id = ?1 UNION ALL SELECT 1 FROM outbox WHERE gmail_id = ?1",
                      (gmail_id,)).fetchone() is not None


def record(db: sqlite3.Connection, email: Email, decision: Decision, invoices: list[dict] = ()) -> None:
    """`invoices`: one dict per attachment with filename, content_type, sha256 and document."""
    with db:
        db.execute("INSERT INTO emails VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (email.gmail_id, email.thread_id, email.sender, email.subject, email.received_at,
                    decision.is_invoice, decision.probability, datetime.now(timezone.utc).isoformat()))
        db.executemany(
            "INSERT INTO invoices (gmail_id, filename, content_type, sha256, document) VALUES (?, ?, ?, ?, ?)",
            [(email.gmail_id, i["filename"], i["content_type"], i["sha256"], i["document"]) for i in invoices])


def not_invoices(db: sqlite3.Connection) -> list[sqlite3.Row]:
    """The emails decided "not invoice", newest first."""
    return db.execute("SELECT * FROM emails WHERE NOT is_invoice ORDER BY received_at DESC").fetchall()


def to_process(db: sqlite3.Connection) -> list[int]:
    """Attachments with work to do: no status yet (not read, or read and not checked), or New (its approval
    request is not sent yet). Oldest first."""
    return [i for (i,) in db.execute(
        "SELECT i.id FROM invoices i LEFT JOIN statuses s ON s.invoice_id = i.id "
        "WHERE s.invoice_id IS NULL OR s.status = 'New' ORDER BY i.id")]


def to_alert(db: sqlite3.Connection) -> list[int]:
    """Invoices that need review and whose alert to the AP team is not sent yet. Oldest first."""
    return [i for (i,) in db.execute(
        "SELECT s.invoice_id FROM statuses s WHERE s.status = 'Needs review' AND NOT EXISTS (SELECT 1 FROM outbox o "
        "WHERE o.reference = 'AP-' || s.invoice_id || '-REVIEW' AND o.sent_at IS NOT NULL) ORDER BY s.invoice_id")]


def outgoing(db: sqlite3.Connection, reference: str) -> sqlite3.Row | None:
    return db.execute("SELECT * FROM outbox WHERE reference = ?", (reference,)).fetchone()


def sending(db: sqlite3.Connection, reference: str, invoice_id: int, recipient: str, subject: str) -> None:
    with db:
        db.execute("INSERT OR IGNORE INTO outbox (reference, invoice_id, recipient, subject) VALUES (?, ?, ?, ?)",
                   (reference, invoice_id, recipient, subject))


def sent(db: sqlite3.Connection, reference: str, gmail_id: str, thread_id: str) -> None:
    with db:
        db.execute("UPDATE outbox SET gmail_id = ?, thread_id = ?, sent_at = ? WHERE reference = ?",
                   (gmail_id, thread_id, datetime.now(timezone.utc).isoformat(), reference))


def move(db: sqlite3.Connection, invoice_id: int, status: str, flag_reason: str | None = None) -> None:
    with db:
        db.execute("UPDATE statuses SET status = ?, flag_reason = ?, updated_at = ? WHERE invoice_id = ?",
                   (status, flag_reason, datetime.now(timezone.utc).isoformat(), invoice_id))


def flagged(db: sqlite3.Connection) -> list[int]:
    """Every invoice with Status Needs review. Oldest first."""
    return [i for (i,) in db.execute("SELECT invoice_id FROM statuses WHERE status = 'Needs review' ORDER BY invoice_id")]


def pending(db: sqlite3.Connection) -> list[tuple[int, int]]:
    """(invoice id, level) of every invoice waiting for an approver. Oldest first."""
    return [(i, int(s[-1])) for i, s in db.execute(
        "SELECT invoice_id, status FROM statuses WHERE status LIKE 'Pending L_' ORDER BY invoice_id")]


def approvals(db: sqlite3.Connection, invoice_id: int) -> list[tuple[int, str]]:
    """(level, when the approving reply arrived) for every level approved so far, in order."""
    return [tuple(r) for r in db.execute("SELECT level, min(received_at) FROM replies WHERE invoice_id = ? "
                                         "AND answer = 'approve' GROUP BY level ORDER BY level", (invoice_id,))]


def reminders(db: sqlite3.Connection, invoice_id: int, level: int) -> int:
    """Reminders sent for this level's request."""
    return db.execute("SELECT count(*) FROM outbox WHERE sent_at IS NOT NULL AND reference LIKE ?",
                      (f"AP-{invoice_id}-L{level}-R_",)).fetchone()[0]


def last_level(db: sqlite3.Connection, invoice_id: int) -> int | None:
    """The highest approval level a request was sent for, or None."""
    return db.execute("SELECT max(CAST(substr(reference, -1) AS INTEGER)) FROM outbox WHERE sent_at IS NOT NULL "
                      "AND reference GLOB ?", (f"AP-{invoice_id}-L[123]",)).fetchone()[0]


def timed_out(db: sqlite3.Connection) -> list[int]:
    return [i for (i,) in db.execute("SELECT invoice_id FROM statuses WHERE status = 'Timed out' ORDER BY invoice_id")]


def handled(db: sqlite3.Connection, gmail_id: str) -> bool:
    """A reply already dealt with, or one of the agent's own emails."""
    return db.execute("SELECT 1 FROM replies WHERE gmail_id = ?1 UNION ALL SELECT 1 FROM outbox WHERE gmail_id = ?1",
                      (gmail_id,)).fetchone() is not None


def in_conversation(db: sqlite3.Connection, thread_id: str) -> bool:
    """True when one of the agent's own emails is in this Gmail conversation."""
    return db.execute("SELECT 1 FROM outbox WHERE thread_id = ?", (thread_id,)).fetchone() is not None


def save_reply(db: sqlite3.Connection, gmail_id: str, invoice_id: int, level: int, sender: str, received_at: str,
               text: str, answer: str, reason: str | None = None) -> None:
    with db:
        db.execute("INSERT OR REPLACE INTO replies VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (gmail_id, invoice_id, level, sender, received_at, text, answer, reason))


def extraction(db: sqlite3.Connection, invoice_id: int) -> tuple[dict | None, int, str | None]:
    """(the stored fields or None, failed attempts so far, why the last one failed)."""
    row = db.execute("SELECT fields, attempts, error FROM extractions WHERE invoice_id = ?", (invoice_id,)).fetchone()
    if row is None:
        return None, 0, None
    return json.loads(row["fields"]) if row["fields"] else None, row["attempts"], row["error"]


def fields(db: sqlite3.Connection, invoice_id: int) -> dict | None:
    """What the invoice says now: what extraction read, with a person's corrections on top. None when the
    file was never read and nobody has entered anything by hand."""
    read = extraction(db, invoice_id)[0]
    row = db.execute("SELECT fields FROM corrections WHERE invoice_id = ?", (invoice_id,)).fetchone()
    if row is None:
        return read
    return (read or dict.fromkeys(FIELDS) | {"document_type": "invoice"}) | json.loads(row["fields"])


def correct(db: sqlite3.Connection, invoice_id: int, edits: dict) -> None:
    """Add a person's corrections ({field: value}) to the ones already stored for this invoice."""
    row = db.execute("SELECT fields FROM corrections WHERE invoice_id = ?", (invoice_id,)).fetchone()
    with db:
        db.execute("INSERT OR REPLACE INTO corrections VALUES (?, ?)",
                   (invoice_id, json.dumps((json.loads(row["fields"]) if row else {}) | edits)))


def earlier(db: sqlite3.Connection, invoice_id: int, duplicate_key: str | None,
            vendor_code: str | None) -> list[dict]:
    """The invoices this one is compared with: the same duplicate key or the same vendor, not replaced, and
    either recorded before this one or, when this one is checked again after a correction, recorded later and
    already sent for approval or decided. Oldest first; each with id, status, duplicate_key and fields."""
    rows = db.execute(
        "SELECT invoice_id, status, duplicate_key FROM statuses WHERE status != 'Superseded' "
        "AND (invoice_id < ?1 OR (invoice_id > ?1 AND status NOT IN ('Needs review', 'Not an invoice'))) "
        "AND (duplicate_key = ?2 OR vendor_code = ?3) ORDER BY invoice_id", (invoice_id, duplicate_key, vendor_code))
    return [{"id": r["invoice_id"], "status": r["status"], "duplicate_key": r["duplicate_key"],
             "fields": fields(db, r["invoice_id"])} for r in rows.fetchall()]


def supersede(db: sqlite3.Connection, invoice_id: int, by: int) -> None:
    """Close an invoice that a revised version replaced. It takes no further part in the duplicate check."""
    with db:
        db.execute("UPDATE statuses SET status = 'Superseded', flag_reason = ?, duplicate_key = NULL, "
                   "updated_at = ? WHERE invoice_id = ?",
                   (f"Replaced by revised invoice {by}", datetime.now(timezone.utc).isoformat(), invoice_id))


def status(db: sqlite3.Connection, invoice_id: int) -> sqlite3.Row | None:
    return db.execute("SELECT * FROM statuses WHERE invoice_id = ?", (invoice_id,)).fetchone()


def set_status(db: sqlite3.Connection, invoice_id: int, *, status: str, flag_reason: str | None,
               vendor_code: str | None, property_code: str | None, due_date: str | None,
               duplicate_key: str | None) -> None:
    with db:
        db.execute("INSERT OR REPLACE INTO statuses VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (invoice_id, status, flag_reason, vendor_code, property_code, due_date, duplicate_key,
                    datetime.now(timezone.utc).isoformat()))


def invoice(db: sqlite3.Connection, invoice_id: int) -> sqlite3.Row:
    return db.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()


def save_fields(db: sqlite3.Connection, invoice_id: int, fields: dict) -> None:
    with db:
        db.execute("INSERT INTO extractions (invoice_id, fields) VALUES (?, ?) "
                   "ON CONFLICT (invoice_id) DO UPDATE SET fields = excluded.fields, error = NULL",
                   (invoice_id, json.dumps(fields)))


def count_failure(db: sqlite3.Connection, invoice_id: int, error: str) -> None:
    with db:
        db.execute("INSERT INTO extractions (invoice_id, attempts, error) VALUES (?, 1, ?) "
                   "ON CONFLICT (invoice_id) DO UPDATE SET attempts = attempts + 1, error = excluded.error",
                   (invoice_id, error))
