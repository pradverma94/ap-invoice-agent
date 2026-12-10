"""Step 9: a flagged invoice waits, and an Excel edit, an email reply or a revised invoice moves it on."""
import base64

from langgraph.types import Command
from openpyxl import load_workbook

from invoice_agent.__main__ import main
from invoice_agent.core import gmail, register, store
from invoice_agent.graph.build import build_email, build_invoice, thread
from invoice_agent.graph.state import Context
from tests.test_gmail import FakeService, raw
from tests.test_register import NOW, PDF
from tests.test_validate import GOOD, PROPERTIES, VENDORS

BAD = {**GOOD, "invoice_number": "KS-2", "total_amount": "5000.00"}   # 4200 + 798 is not 5000
REVISED = {**BAD, "tax_amount": "800.00"}                               # the vendor's corrected version
READS = {b"1": GOOD, b"2": BAD, b"3": REVISED}


def read_llm(document):
    return READS[base64.b64decode(document["file"]["file_data"].split(",", 1)[1])[-1:]]


def mail(subject, last):
    return raw(subject, attach=[(f"{subject}.pdf", "application", "pdf", PDF + last)])


def processed(tmp_path, mails):
    ctx = Context(gmail.Gmail(FakeService(mails)), store.connect(tmp_path), tmp_path,
                  lambda s, q: {"is_invoice": {"noul": 0.99}}, read_llm, VENDORS, PROPERTIES)
    graph = build_invoice(ctx)
    for gmail_id in reversed(list(mails)):
        build_email(ctx).invoke({"gmail_id": gmail_id})
    for invoice_id in store.to_process(ctx.db):
        graph.invoke({"invoice_id": invoice_id}, thread(invoice_id))
    return ctx, graph


def run(tmp_path, service):
    return main(["--data", str(tmp_path), "run"], connect=lambda secrets: gmail.Gmail(service),
                ask=lambda s, q: {"is_invoice": {"noul": 0.99}}, read=read_llm)


def type_in(tmp_path, row_id, column, value):
    """A person types into one cell of the register and saves."""
    path = tmp_path / register.FILENAME
    wb = load_workbook(path)
    ws = wb["Invoices"]
    columns = {c.value: c.column for c in ws[1]}
    row = next(r for r in range(2, ws.max_row + 1) if str(ws.cell(r, columns["ID"]).value) == row_id)
    ws.cell(row, columns[column]).value = value
    wb.save(path)


def status(ctx_or_path, row_id):
    row = register.read(ctx_or_path)[row_id]
    return row["Status"], row["Flag Reason"]


# --- 1. a person corrects the register ---

def test_a_flagged_invoice_waits_for_a_fix_and_a_clean_one_for_its_approver(tmp_path):
    ctx, graph = processed(tmp_path, {"m2": mail("bad", b"2"), "m1": mail("good", b"1")})
    assert graph.get_state(thread(1)).next == ("wait_reply",) and graph.get_state(thread(2)).next == ("wait_fix",)


def test_an_edit_in_the_register_clears_the_flag_on_the_next_run(tmp_path, capsys):
    service = FakeService({"m1": mail("bad", b"2")})
    run(tmp_path, service)
    assert status(tmp_path, "1") == ("Needs review", "Total 5,000.00 does not equal Net 4,200.00 + Tax 798.00")
    type_in(tmp_path, "1", "Tax", 800)
    capsys.readouterr()
    assert run(tmp_path, service) == 0
    out = capsys.readouterr().out
    assert "invoice 1  corrected in the register: tax_amount = 800.00  -> Pending L1" in out and "0 rows added, 1 rows updated" in out
    row = register.read(tmp_path)["1"]
    assert (row["Status"], row["Flag Reason"], row["Tax"], row["Approval Levels"]) == ("Pending L1", None, 800, 2)
    assert row["Current Approver"] == "ap-test+manager.p002@gmail.com"
    run(tmp_path, service)
    assert "corrected" not in capsys.readouterr().out  # the correction is in the record: nothing to do again


def test_an_edit_that_does_not_fix_it_keeps_the_flag_and_the_next_edit_can_still_clear_it(tmp_path, capsys):
    service = FakeService({"m1": mail("bad", b"2")})
    run(tmp_path, service)
    type_in(tmp_path, "1", "Tax", 799)
    run(tmp_path, service)
    assert status(tmp_path, "1") == ("Needs review", "Total 5,000.00 does not equal Net 4,200.00 + Tax 799.00")
    type_in(tmp_path, "1", "Total", "4,999.00")  # typed as text
    run(tmp_path, service)
    assert status(tmp_path, "1") == ("Pending L1", None)
    assert store.fields(store.connect(tmp_path), 1)["total_amount"] == "4999.00"


def test_a_cell_that_cannot_be_used_and_an_edit_on_a_clean_invoice_change_nothing(tmp_path, capsys):
    service = FakeService({"m2": mail("bad", b"2"), "m1": mail("good", b"1")})
    run(tmp_path, service)
    type_in(tmp_path, "2", "Total", "about five thousand")
    type_in(tmp_path, "1", "Total", 1.0)  # not flagged: the agent does not act on it
    capsys.readouterr()
    run(tmp_path, service)
    assert "corrected" not in capsys.readouterr().out
    assert register.edits(store.connect(tmp_path), tmp_path) == {}


def test_a_missing_due_date_can_be_typed_in_as_a_date(tmp_path):
    from datetime import datetime
    READS[b"4"] = {**GOOD, "invoice_number": "KS-4", "payment_terms_days": None}
    service = FakeService({"m1": mail("nodue", b"4")})
    run(tmp_path, service)
    assert status(tmp_path, "1")[0] == "Needs review"
    type_in(tmp_path, "1", "Due Date", datetime(2026, 12, 31))
    run(tmp_path, service)
    assert status(tmp_path, "1") == ("Pending L1", None) and register.read(tmp_path)["1"]["Due Date"] == "2026-12-31"


def test_an_invoice_flagged_before_threads_were_saved_can_still_be_corrected(tmp_path):
    service = FakeService({"m1": mail("bad", b"2")})
    run(tmp_path, service)
    (tmp_path / "graph.db").unlink()
    type_in(tmp_path, "1", "Tax", 800)
    run(tmp_path, service)
    assert status(tmp_path, "1") == ("Pending L1", None)


def test_correcting_an_old_invoice_never_makes_it_a_duplicate_of_a_newer_one(tmp_path):
    ctx, graph = processed(tmp_path, {"m2": mail("again", b"2"), "m1": mail("bad", b"2")})
    assert "Duplicate of invoice 1" in store.status(ctx.db, 2)["flag_reason"]
    state = graph.invoke(Command(resume={"tax_amount": "800.00"}), thread(1))
    assert (state["status"], state["flag_reason"], state["corrected"]) == ("Pending L1", None, ["tax_amount"])


# --- 2. someone replies by email ---

def test_a_reply_in_the_thread_of_a_flagged_invoice_is_named_in_its_flag_and_gets_no_row(tmp_path):
    ctx, _ = processed(tmp_path, {"m2": raw("Re: bad"), "m1": mail("bad", b"2")})
    with ctx.db:
        ctx.db.execute("UPDATE emails SET thread_id = 'thread-m1', received_at = '2026-12-02T10:00:00+00:00' "
                       "WHERE gmail_id = 'm2'")
    register.sync(ctx.db, tmp_path, PROPERTIES, NOW)
    assert list(register.read(tmp_path)) == ["1"]
    assert status(tmp_path, "1") == ("Needs review", "Total 5,000.00 does not equal Net 4,200.00 + Tax 798.00; "
                                     'Reply received 2026-12-02 10:00 UTC: see email "Re: bad"')
    assert store.fields(ctx.db, 1)["tax_amount"] == "798.00"  # nothing in the reply is applied


# --- 3. the vendor sends a revised invoice ---

def test_a_revised_invoice_replaces_the_one_still_in_review(tmp_path):
    ctx, _ = processed(tmp_path, {"m2": mail("revised", b"3"), "m1": mail("bad", b"2")})
    register.sync(ctx.db, tmp_path, PROPERTIES, NOW)
    assert status(tmp_path, "1") == ("Superseded", "Replaced by revised invoice 2")
    assert status(tmp_path, "2") == ("Pending L1", None)
    assert register.edits(ctx.db, tmp_path) == {}


def test_a_revision_of_an_invoice_already_cleared_stays_flagged(tmp_path):
    ctx, _ = processed(tmp_path, {"m2": mail("bad", b"2"), "m1": mail("revised", b"3")})
    assert store.status(ctx.db, 1)["status"] == "Pending L1"
    assert tuple(store.status(ctx.db, 2))[1:3] == ("Needs review", (
        "Total 5,000.00 does not equal Net 4,200.00 + Tax 798.00; Revised version of invoice 1 (Pending L1): "
        "Tax 800.00 -> 798.00: a person decides which one stands"))


def test_a_third_copy_after_a_replacement_is_a_duplicate_of_the_one_that_stands(tmp_path):
    ctx, _ = processed(tmp_path, {"m3": mail("copy", b"3"), "m2": mail("revised", b"3"), "m1": mail("bad", b"2")})
    assert store.status(ctx.db, 3)["flag_reason"] == "Duplicate of invoice 2: same vendor and invoice number"
