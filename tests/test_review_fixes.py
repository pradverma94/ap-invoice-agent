"""Fixes from the code review: an answer or a correction already received is never lost, whatever stops a pass."""
import sqlite3

import httplib2
import pytest
from langgraph.checkpoint.sqlite import SqliteSaver
from googleapiclient.errors import HttpError

from invoice_agent.core import store
from tests.test_fixes import FakeService, mail, run, status, type_in
from tests.test_reminders import Late
from tests.test_replies import QUOTED, Case


class Crash(BaseException):
    """The process dies here (a kill, a power cut): nothing after this line runs."""


def crash_after(monkeypatch, name, on_disk=None):
    """`store.<name>` writes, then the process dies. `on_disk` collects what graph.db holds at that moment for
    invoice 1: a kill gives LangGraph no chance to finish saving, so only what is already on disk counts."""
    real = getattr(store, name)

    def write_then_die(db, *args, **kwargs):
        real(db, *args, **kwargs)
        if on_disk is not None:
            folder = db.execute("PRAGMA database_list").fetchone()[2].rsplit("/", 1)[0]
            saved = SqliteSaver(sqlite3.connect(f"{folder}/graph.db")).get_tuple(
                {"configurable": {"thread_id": "invoice-1", "checkpoint_ns": ""}})
            on_disk.append(saved.checkpoint["channel_values"])
        raise Crash
    monkeypatch.setattr(store, name, write_then_die)


# --- 1. a crash right after the record was written ---

def test_a_crash_right_after_a_reply_is_stored_still_approves_on_the_next_pass(tmp_path, monkeypatch):
    case = Case(tmp_path, b"5")
    case.service.reply("r1", "AP-1-L1", "Approved" + QUOTED, "AP <ap-test@gmail.com>")
    on_disk = []
    crash_after(monkeypatch, "save_reply", on_disk)
    with pytest.raises(Crash):
        case.run()
    assert on_disk[0].get("reply", {}).get("gmail_id") == "r1"  # the reply is safe in graph.db before it is stored
    monkeypatch.undo()
    assert case.run() == 0
    assert case.row()[0] == "Approved"


def test_a_crash_right_after_a_correction_is_stored_still_carries_the_invoice_on(tmp_path, monkeypatch):
    service = FakeService({"m1": mail("bad", b"2")})
    run(tmp_path, service)
    assert status(tmp_path, "1")[0] == "Needs review"
    type_in(tmp_path, "1", "Tax", 800)
    crash_after(monkeypatch, "correct")
    with pytest.raises(Crash):
        run(tmp_path, service)
    monkeypatch.undo()
    run(tmp_path, service)
    assert status(tmp_path, "1") == ("Pending L1", None)


# --- 2. an invoice held by a failed send is not chased ---

def test_an_approval_whose_next_request_failed_is_not_timed_out_meanwhile(tmp_path):
    case = Late(tmp_path, b"6")
    case.at(2), case.at(4)
    assert case.reg() == ("Pending L1", 2)
    case.service.reply("r1", "AP-1-L1", "Approved" + QUOTED, "AP <ap-test@gmail.com>")
    real, fail = case.service.send, [True]

    def once(userId, body):                       # Gmail refuses the L2 request once, then works again
        if fail and fail.pop():
            raise HttpError(httplib2.Response({"status": 503}), b"backend error")
        return real(userId, body)
    case.service.send = once
    assert case.at(5) == 1                       # the L2 request could not go out: held
    assert case.reg()[0] == "Pending L1"         # not Timed out: the L1 approval is kept
    assert case.at(5) == 0
    assert case.reg()[0] == "Pending L2"


# --- 3. the saved threads (graph.db) are lost ---

def test_a_pending_invoice_whose_saved_thread_is_lost_still_takes_its_approval(tmp_path, capsys):
    case = Case(tmp_path, b"6")
    (tmp_path / "graph.db").unlink()
    capsys.readouterr()
    case.answer("AP-1-L1", "Approved")
    assert "invoice 1  saved thread rebuilt from the record (Pending L1)" in capsys.readouterr().out
    assert case.row()[:2] == ("Pending L2", "ap-test+regional.head@gmail.com")
    case.answer("AP-1-L2", "approve"), case.answer("AP-1-L3", "approve")
    assert case.row()[0] == "Approved"
