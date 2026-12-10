"""Steps 10 and 11: every email the agent sends goes through `deliver`, so nothing is sent twice.

The reference (AP-3-L1) is written to the record before the send and completed after it. If a run died in
between, the next one looks in Gmail's Sent folder for the reference before sending again.

A new email carries its reference in the subject. A follow-up (a reminder) goes into the thread of the email
it follows, as a reply to it with that email's subject, and carries its own reference in its text.
"""
from __future__ import annotations

import sqlite3

from . import store
from .gmail import Attachment, Gmail


def deliver(db: sqlite3.Connection, mailbox: Gmail, dry_run: bool, reference: str, invoice_id: int, to: str,
            subject: str, text: str, attachments: list[Attachment] = (), follows: str | None = None) -> bool:
    """True when the email is sent (now or earlier). A dry run prints it and sends nothing: False.
    `follows`: the Gmail id of the email this one is a follow-up to; `subject` is then not used."""
    row = store.outgoing(db, reference)
    if row is not None and row["sent_at"]:
        return True
    if row is not None:  # a run stopped between the send and the record: did the email go out?
        found = mailbox.search(f'in:sent "{reference}"' if follows else f'in:sent subject:"{reference}"', 1)
        if found:
            store.sent(db, reference, found[0], mailbox.fetch(found[0]).thread_id)
            return True
    thread = {}
    if follows:
        first = mailbox.fetch(follows)
        heading, thread = f"Re: {first.subject}", {"thread_id": first.thread_id, "in_reply_to": first.message_id or None}
    else:
        heading = f"{subject} [{reference}]"
    if dry_run:
        print(f"\n    [dry run, not sent]  To: {to}\n    Subject: {heading}")
        print("".join(f"      | {line}\n" for line in text.splitlines())
              + "".join(f"      attached: {a.filename} ({len(a.data):,} bytes)\n" for a in attachments), end="")
        return False
    store.sending(db, reference, invoice_id, to, subject)
    store.sent(db, reference, *mailbox.send(to, heading, text, attachments, **thread))
    return True
