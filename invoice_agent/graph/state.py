"""What the nodes work with (Context, built once per run), what one pass over the mailbox carries
(IntakeState), what one email's branch of that pass carries (State), what one attachment's pass through
the invoice graph carries (InvoiceState), and what a conversation with the chat assistant carries (ChatState)."""
from __future__ import annotations

import operator
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Callable, TypedDict

from ..core import classify, extract
from ..core.decide import Decision
from ..core.gmail import Email, Gmail


@dataclass
class Context:
    mailbox: Gmail
    db: sqlite3.Connection
    data_dir: Path
    ask: Callable  # asks the Decisions API
    read: Callable = extract.ask_openrouter  # asks the LLM that reads an attachment
    vendors: list[dict] = field(default_factory=list)     # vendor_master.csv
    properties: list[dict] = field(default_factory=list)  # property_master.csv
    checkpointer: object = None  # where the invoice graph keeps its paused threads; in memory when None
    dry_run: bool = False        # print the emails the agent would send; send nothing
    ap_address: str = ""         # where "needs review" alerts go; none are sent when empty
    classify: Callable = classify.ask_openrouter  # asks the LLM that reads an approver's reply
    now: Callable = lambda: datetime.now(timezone.utc)  # the clock reminders and time-outs go by
    held: list[int] = field(default_factory=list)  # invoices this pass could not finish: tried again next pass


class IntakeState(TypedDict, total=False):
    query: str    # a Gmail search, as in the search box
    limit: int    # how many new emails one pass takes
    new: list[str]  # gmail -> the branches: ids of the emails this pass takes
    waiting: int    # new emails left for the next pass
    emails: Annotated[list[dict], operator.add]  # one summary per recorded email, from its branch


class State(TypedDict, total=False):
    gmail_id: str
    email: Email
    decision: Decision
    invoices: list[dict]  # split -> record: one per attachment: filename, content_type, sha256, document
    emails: Annotated[list[dict], operator.add]  # record -> the pass: this email's summary


class ChatState(TypedDict, total=False):
    messages: Annotated[list[dict], operator.add]  # the conversation, as chat-completion messages
    rounds: int                                    # tool rounds used for the current question


class InvoiceState(TypedDict, total=False):
    invoice_id: int
    fields: dict      # what extraction read; absent when the file is not read (yet)
    error: str        # why the last attempt to read it failed
    exhausted: bool   # every attempt failed: the file is given up and flagged
    status: str       # validate: New, Needs review or Not an invoice
    flag_reason: str | None
    edits: dict | None    # wait_fix -> validate: a person's corrections, not stored yet
    corrected: list[str]  # wait_fix: the fields a person corrected last
    level: int            # send: the approval level asked now (1, 2 or 3)
    reply: dict           # wait_reply: the approver's reply: gmail_id, sender, received_at, text
    answer: str | None    # classify: approve, reject, question, unclear; None when the LLM could not be asked
    reason: str | None    # classify: the approver's reason or question
