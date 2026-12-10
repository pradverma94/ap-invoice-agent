"""Step 8: the Excel register, written from the record. Fake Gmail and LLM; real openpyxl files."""
import base64
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from invoice_agent.__main__ import main
from invoice_agent.core import approval, gmail, match, register, store
from invoice_agent.graph.build import build_email, build_invoice, thread
from invoice_agent.graph.state import Context
from tests.test_gmail import FakeService, raw
from tests.test_validate import GOOD, PROPERTIES, VENDORS

NOW = datetime(2026, 12, 10, 9, 30, tzinfo=timezone.utc)
PDF, PNG = b"%PDF-1.4 invoice", b"\x89PNG logo"
BAD = {**GOOD, "invoice_number": "KS-2", "total_amount": "5000.00"}


def read_llm(document):
    """A PDF with a 2 in it is the bad invoice, another PDF the good one, anything else is not an invoice."""
    if document["type"] != "file":
        return {"document_type": "not_an_invoice"}
    data = base64.b64decode(document["file"]["file_data"].split(",", 1)[1])
    return BAD if data.endswith(b"2") else GOOD


def processed(tmp_path, mails):
    ctx = Context(gmail.Gmail(FakeService(mails)), store.connect(tmp_path), tmp_path,
                  lambda s, q: {"is_invoice": {"noul": 0.99}}, read_llm, VENDORS, PROPERTIES)
    for gmail_id in reversed(list(mails)):
        build_email(ctx).invoke({"gmail_id": gmail_id})
    for invoice_id in store.to_process(ctx.db):
        build_invoice(ctx).invoke({"invoice_id": invoice_id}, thread(invoice_id))
    return ctx


def sync(ctx, now=NOW):
    return register.sync(ctx.db, ctx.data_dir, PROPERTIES, now)


MAILS = {"m2": raw("No file"),
         "m1": raw("Invoices", attach=[("good.pdf", "application", "pdf", PDF), ("logo.png", "image", "png", PNG),
                                       ("bad.pdf", "application", "pdf", PDF + b"2")])}


@pytest.mark.parametrize("total, levels", [("0.01", 1), ("1000.00", 1), ("1000.01", 2), ("10000.00", 2),
                                           ("10000.01", 3)])
def test_approval_levels_follow_the_total(total, levels):
    assert approval.levels(Decimal(total)) == levels


def test_one_row_per_invoice_with_every_column_and_no_row_for_a_logo(tmp_path):
    ctx = processed(tmp_path, MAILS)
    assert sync(ctx) == (3, 0)
    ws = load_workbook(tmp_path / register.FILENAME)["Invoices"]
    assert [c.value for c in ws[1]] == register.COLUMNS
    rows = register.read(tmp_path)
    assert list(rows) == ["1", "3", "email m2"]  # 2 is the logo
    assert rows["1"] == {
        "Received At": "2026-11-30 08:34 UTC", "Sender Email": "billing@vendor.test", "Email Subject": "Invoices",
        "Vendor Name": "Kessel & Sohn Heizungstechnik KG", "Invoice Number": "KS-88213",
        "Invoice Date": "2026-11-20", "Currency": "EUR", "Net Amount": 4200.0, "Tax": 798.0, "Total": 4998.0,
        "Bank Account": "DE89370400440532013000", "Property Name": "Rheinblick Tower", "Due Date": "2026-12-20",
        "Vendor Code": "V002", "Property Code": "P002",
        "Current Approver": "manager.p002@example-realty.test", "Approval Levels": 2,
        "Status": "Pending L1", "Flag Reason": None, "Reminders Sent": 0, "Last Updated": "2026-12-10 09:30 UTC",
        "Document Link": rows["1"]["Document Link"], "ID": "1"}
    assert rows["1"]["Document Link"].startswith("originals/") and ws.cell(2, 22).hyperlink.target == rows["1"]["Document Link"]


def test_a_flagged_invoice_has_its_row_its_reason_and_no_approval_plan(tmp_path):
    sync(processed(tmp_path, MAILS))
    row = register.read(tmp_path)["3"]
    assert (row["Status"], row["Flag Reason"]) == ("Needs review", "Total 5,000.00 does not equal Net 4,200.00 + Tax 798.00")
    assert row["Total"] == 5000.0 and row["Current Approver"] is None and row["Approval Levels"] is None


def test_a_bank_account_that_fails_its_checksum_is_left_blank_in_the_register(tmp_path):
    ctx = processed(tmp_path, {"m1": raw("Invoice", attach=[("good.pdf", "application", "pdf", PDF)])})
    store.save_fields(ctx.db, 1, {**GOOD, "iban": "DE89370400440532013009"})
    sync(ctx)
    assert register.read(tmp_path)["1"]["Bank Account"] is None


def test_an_invoice_email_without_an_attachment_gets_a_flagged_row(tmp_path):
    sync(processed(tmp_path, MAILS))
    row = register.read(tmp_path)["email m2"]
    assert (row["Email Subject"], row["Status"], row["Flag Reason"]) == ("No file", "Needs review", register.NO_ATTACHMENT)


def test_a_second_sync_changes_nothing_and_does_not_touch_the_file(tmp_path):
    ctx = processed(tmp_path, MAILS)
    sync(ctx)
    before = (tmp_path / register.FILENAME).stat().st_mtime_ns
    assert sync(ctx, datetime(2027, 1, 1, tzinfo=timezone.utc)) == (0, 0)
    assert (tmp_path / register.FILENAME).stat().st_mtime_ns == before


def test_a_persons_entry_is_kept_and_the_agents_cells_follow_the_record(tmp_path):
    ctx = processed(tmp_path, MAILS)
    sync(ctx)
    path = tmp_path / register.FILENAME
    wb = load_workbook(path)
    ws = wb["Invoices"]
    columns = {c.value: c.column for c in ws[1]}
    ws.cell(3, columns["Total"]).value = 4998.0           # a person corrects the bad invoice's total
    ws.cell(3, columns["Status"]).value = "Approved"      # and scribbles in the agent's column
    ws.insert_cols(1)                                     # and adds a column of their own
    ws.cell(1, 1).value = "My notes"
    wb.save(path)
    assert sync(ctx, datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)) == (0, 1)
    row = register.read(tmp_path)["3"]
    assert row["Total"] == 4998.0 and row["Status"] == "Needs review" and row["Last Updated"] == "2026-12-11 08:00 UTC"
    assert register.read(tmp_path)["1"]["Last Updated"] == "2026-12-10 09:30 UTC"  # untouched row keeps its time


def test_a_value_starting_with_an_equals_sign_stays_text(tmp_path):
    ctx = processed(tmp_path, {"m1": raw("=HYPERLINK(\"http://x\")", attach=[("good.pdf", "application", "pdf", PDF)])})
    sync(ctx)
    cell = load_workbook(tmp_path / register.FILENAME)["Invoices"].cell(2, 3)
    assert cell.data_type == "s" and cell.value == '=HYPERLINK("http://x")'


def test_a_register_without_one_of_its_columns_stops_with_what_to_do(tmp_path):
    ctx = processed(tmp_path, MAILS)
    sync(ctx)
    path = tmp_path / register.FILENAME
    wb = load_workbook(path)
    wb["Invoices"].cell(1, 18).value = "State"
    wb.save(path)
    with pytest.raises(register.RegisterError, match="exactly one column named Status"):
        sync(ctx)
    path.write_bytes(b"not a workbook")
    with pytest.raises(register.RegisterError, match="cannot be read"):
        sync(ctx)


def test_while_the_register_is_open_in_excel_nothing_is_written_and_the_rows_wait(tmp_path, capsys):
    ctx = processed(tmp_path, {"m1": raw("Invoice", attach=[("good.pdf", "application", "pdf", PDF)])})
    sync(ctx)
    owner = tmp_path / "~$invoice_register.xlsx"
    owner.write_bytes(b"")                          # Excel has it open
    assert sync(ctx) == (0, 0)                      # nothing to write: no complaint
    store.set_status(ctx.db, 1, status="Needs review", flag_reason="x", vendor_code=None, property_code=None,
                     due_date=None, duplicate_key=None)
    before = (tmp_path / register.FILENAME).read_bytes()
    with pytest.raises(register.RegisterOpen, match="open in Excel: 1 rows are waiting"):
        sync(ctx)
    assert (tmp_path / register.FILENAME).read_bytes() == before
    owner.unlink()                                  # closed again
    assert sync(ctx) == (0, 1) and register.read(tmp_path)["1"]["Status"] == "Needs review"


def test_an_open_register_does_not_fail_the_run(tmp_path, capsys):
    (tmp_path / "~$invoice_register.xlsx").write_bytes(b"")
    (tmp_path / register.FILENAME).write_bytes(b"")  # never opened: the lock is seen before anything is saved
    (tmp_path / register.FILENAME).unlink()
    service = FakeService({"m1": raw("Invoice", attach=[("good.pdf", "application", "pdf", PDF)])})
    assert main(["--data", str(tmp_path), "run"], connect=lambda secrets: gmail.Gmail(service),
                ask=lambda s, q: {"is_invoice": {"noul": 0.99}}, read=read_llm) == 0
    assert "is open in Excel: 1 rows are waiting" in capsys.readouterr().out


def test_sample_approvers_become_plus_addresses_of_the_mailbox_and_real_ones_are_left_alone():
    properties = [{"property_code": "P1", "l1_approver": "manager.p001@example-realty.test",
                   "l2_approver": "Real.Person@company.com", "l3_approver": ""}]
    assert approval.reachable(properties, "ap-test@gmail.com") == [{
        "property_code": "P1", "l1_approver": "ap-test+manager.p001@gmail.com",
        "l2_approver": "Real.Person@company.com", "l3_approver": ""}]


def test_run_shows_the_reachable_approver_in_the_register(tmp_path):
    service = FakeService({"m1": raw("Invoice", attach=[("good.pdf", "application", "pdf", PDF)])})
    main(["--data", str(tmp_path), "run"], connect=lambda secrets: gmail.Gmail(service),
         ask=lambda s, q: {"is_invoice": {"noul": 0.99}}, read=read_llm)
    assert register.read(tmp_path)["1"]["Current Approver"] == "ap-test+manager.p002@gmail.com"


def test_no_invoices_means_no_file(tmp_path):
    ctx = processed(tmp_path, {})
    assert sync(ctx) == (0, 0) and not (tmp_path / register.FILENAME).exists()


def test_run_writes_the_register_and_a_second_run_adds_no_rows(tmp_path, capsys):
    service = FakeService(MAILS)
    kw = dict(connect=lambda secrets: gmail.Gmail(service), ask=lambda s, q: {"is_invoice": {"noul": 0.99}},
              read=read_llm)
    assert main(["--data", str(tmp_path), "run"], **kw) == 0
    assert "invoice_register.xlsx: 3 rows added, 0 rows updated" in capsys.readouterr().out
    assert main(["--data", str(tmp_path), "run"], **kw) == 0
    assert "invoice_register.xlsx: 0 rows added, 0 rows updated" in capsys.readouterr().out
    assert len(register.read(tmp_path)) == 3
