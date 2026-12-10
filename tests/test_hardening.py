"""The high-severity findings of the end-to-end bug hunt, one test each. Fake Gmail and LLMs."""
import base64
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httplib2
import pytest
import requests
from fastapi.testclient import TestClient
from googleapiclient.errors import HttpError

from invoice_agent.__main__ import main
from invoice_agent.api import create_app
from invoice_agent.core import gmail, register, store, validate
from tests.test_fixes import READS, mail, read_llm, type_in
from tests.test_gmail import raw
from tests.test_reminders import Late
from tests.test_replies import Case, reply_llm
from tests.test_send import Mailbox
from tests.test_validate import GOOD

SMALL = {"net_amount": "100.00", "tax_amount": "19.00", "total_amount": "119.00"}
BIG = {"net_amount": "10000.00", "tax_amount": "1900.00", "total_amount": "11900.00"}
READS[b"5"] = {**GOOD, **SMALL, "invoice_number": "KS-5"}
READS[b"6"] = {**GOOD, **BIG, "invoice_number": "KS-6"}
READS[b"P"] = {**GOOD, **SMALL, "invoice_number": "LH-1", "property_name": "Lindenhof Residences"}  # property P001
READS[b"Q"] = {**GOOD, **SMALL, "invoice_number": "RT-1", "invoice_date": "2026-11-21"}             # property P002
MASTERS = Path(__file__).resolve().parent.parent / "masters"


def go(data, service, *flags, masters=None, read=read_llm, reply=None):
    return main((["--masters", str(masters)] if masters else []) + ["--data", str(data), "run", *flags],
                connect=lambda secrets: gmail.Gmail(service), ask=lambda s, q: {"is_invoice": {"noul": 0.99}},
                read=read, reply=reply or reply_llm([]))


def status(data, invoice_id):
    row = store.status(store.connect(data), invoice_id)
    return row and row["status"]


def down(text):
    raise requests.ConnectionError("no network")


# 1 -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("typed, stored", [
    ("4998,00", "4998.00"), ("4.998,00", "4998.00"), ("4,998.00", "4998.00"), ("4998.5", "4998.50"),
    ("1.234.567,89", "1234567.89"), ("4 998,00", "4998.00"), (4998, "4998.00"), (4998.5, "4998.50"),
    ("-12,50", "-12.50"), ("1.234.56", None), ("12,345,6", None), ("NaN", None), ("about 5000", None),
    (float("nan"), None)])
def test_an_amount_typed_in_the_register_is_read_as_a_person_means_it(typed, stored):
    assert register._typed("total_amount", typed) == stored


def test_a_decimal_comma_does_not_multiply_the_amount_by_100(tmp_path):
    service = Mailbox({"m1": mail("bad", b"2")})  # total 5000.00: flagged
    go(tmp_path, service)
    type_in(tmp_path, "1", "Total", "4998,00")
    go(tmp_path, service)
    assert store.fields(store.connect(tmp_path), 1)["total_amount"] == "4998.00"
    assert "EUR 4,998.00 [AP-1-L1]" in service.sent[-1].subject


# 2 -------------------------------------------------------------------------------------------------------
def test_a_reference_inside_an_invoice_number_does_not_move_another_invoice(tmp_path):
    READS[b"B"] = {**GOOD, **SMALL, "invoice_number": "X [AP-1-L1]"}
    case = Case(tmp_path, b"6")  # invoice 1: 11,900.00, three levels
    case.service.mails = {"m2": mail("small", b"B"), **case.service.mails}
    case.run()
    assert case.service.sent[-1].subject.endswith("X [AP-1-L1], Kessel & Sohn Heizungstechnik KG, EUR 119.00 [AP-2-L1]")
    case.service.reply("r1", "AP-2-L1", "Approved", subject="Re: " + case.service.sent[-1].subject)
    case.run()
    assert (status(tmp_path, 1), status(tmp_path, 2)) == ("Pending L1", "Approved")


# 3 -------------------------------------------------------------------------------------------------------
def test_an_old_reply_does_not_approve_a_new_invoice_with_the_same_reference(tmp_path, capsys):
    old, new = tmp_path / "old", tmp_path / "new"
    service = Mailbox({"m1": mail("small", b"5")})
    go(old, service)
    service.reply("r1", "AP-1-L1", "Approved")
    go(old, service)
    assert status(old, 1) == "Approved"
    del service.mails["m1"]  # later: a fresh data folder on the same mailbox, ids start at 1 again
    service.mails = {"m9": mail("big", b"6"), **service.mails}
    go(new, service)
    assert status(new, 1) == "Pending L1"
    assert "invoice 1  email from ap-test@gmail.com ignored: it is not a reply to the L1 request" in capsys.readouterr().out


# 4 -------------------------------------------------------------------------------------------------------
def test_correcting_a_row_to_an_invoice_already_in_approval_flags_it_as_a_duplicate(tmp_path):
    READS[b"a"] = {**GOOD, "invoice_number": "KS-88218", "total_amount": "4999.00"}  # number and total misread
    service = Mailbox({"m2": mail("resent", b"1"), "m1": mail("first", b"a")})       # then re-sent, read correctly
    go(tmp_path, service)
    assert (status(tmp_path, 1), status(tmp_path, 2)) == ("Needs review", "Pending L1")
    type_in(tmp_path, "1", "Invoice Number", "KS-88213")
    type_in(tmp_path, "1", "Total", 4998)
    go(tmp_path, service)
    row = register.read(tmp_path)["1"]
    assert (row["Status"], row["Flag Reason"]) == ("Needs review", "Duplicate of invoice 2: same vendor and invoice number")
    assert [m.subject[-10:] for m in service.sent if "Approval" in m.subject] == [" [AP-2-L1]"]


# 5 -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("days, sent", [(2, 1), (5, 3)])
def test_an_answer_the_llm_could_not_read_yet_is_not_chased_or_timed_out(tmp_path, days, sent):
    case = Late(tmp_path, b"5")
    if days == 5:
        case.at(2), case.at(4)  # both reminders went out
    case.service.reply("r1", "AP-1-L1", "Approved")
    when = (datetime.now(timezone.utc) + timedelta(days=days, minutes=1)).isoformat()
    go(tmp_path, case.service, "--now", when, reply=down)
    assert case.reg()[0] == "Pending L1" and len(case.service.sent) == sent
    case.at(days + 0.1)  # the LLM is back
    assert case.reg()[0] == "Approved" and len(case.service.sent) == sent


# 6 -------------------------------------------------------------------------------------------------------
def test_an_email_in_an_unknown_character_set_is_read_and_does_not_stop_the_pass(tmp_path):
    odd = (b"From: a@b.test\r\nTo: ap-test@gmail.com\r\nSubject: Hallo\r\nMIME-Version: 1.0\r\n"
           b"Content-Type: text/plain; charset=\"x-unknown\"\r\nContent-Transfer-Encoding: 8bit\r\n\r\nGr\xc3\xbc\xc3\x9fe\r\n")
    assert gmail.parse(odd, "m", "t", 0).text == "Grüße"
    service = Mailbox({"m2": mail("good", b"1"), "m1": odd})
    assert go(tmp_path, service) == 0 and status(tmp_path, 1) == "Pending L1"


# 7 -------------------------------------------------------------------------------------------------------
def test_a_value_read_over_two_lines_becomes_one_line(tmp_path):
    READS[b"f"] = {**GOOD, "vendor_name": "Kessel & Sohn\nHeizungstechnik\x0b KG\x00"}
    service = Mailbox({"m1": mail("two lines", b"f")})
    assert go(tmp_path, service) == 0 and status(tmp_path, 1) == "Pending L1"
    assert register.read(tmp_path)["1"]["Vendor Name"] == "Kessel & Sohn Heizungstechnik KG"


def test_a_line_break_typed_in_a_register_cell_does_not_break_the_subject(tmp_path):
    service = Mailbox({"m1": mail("bad", b"2")})
    go(tmp_path, service)
    type_in(tmp_path, "1", "Total", 4998)
    type_in(tmp_path, "1", "Invoice Number", "KS-2\nA")
    assert go(tmp_path, service) == 0 and "invoice KS-2 A," in service.sent[-1].subject


# 8 -------------------------------------------------------------------------------------------------------
def test_a_file_the_llm_service_refuses_is_flagged_and_the_next_invoice_goes_on(tmp_path):
    refused = requests.Response()
    refused.status_code = 400

    def read(document):
        if base64.b64decode(document["file"]["file_data"].split(",", 1)[1])[-1:] == b"x":
            raise requests.HTTPError("400 Client Error: invalid PDF", response=refused)
        return read_llm(document)
    service = Mailbox({"m2": mail("good", b"1"), "m1": mail("broken", b"x")})
    go(tmp_path, service, read=read)
    assert (status(tmp_path, 1), status(tmp_path, 2)) == (None, "Pending L1")
    go(tmp_path, service, read=read), go(tmp_path, service, read=read)
    row = register.read(tmp_path)["1"]
    assert (row["Status"], row["Flag Reason"]) == ("Needs review", validate.UNREADABLE)


def test_an_outage_of_the_llm_service_still_stops_the_pass_and_counts_nothing(tmp_path):
    def read(document):
        raise requests.HTTPError("503 Server Error", response=None)
    service = Mailbox({"m1": mail("good", b"1")})
    assert go(tmp_path, service, read=read) == 1
    assert store.extraction(store.connect(tmp_path), 1) == (None, 0, None)


# 9 -------------------------------------------------------------------------------------------------------
class Refusing(Mailbox):
    """Gmail refuses every email to one address."""
    def __init__(self, mails, refused):
        super().__init__(mails)
        self.refused = refused

    def send(self, userId, body):
        if any(self.refused in to for to in gmail.parse(base64.urlsafe_b64decode(body["raw"]), "", "", 0).to):
            raise HttpError(httplib2.Response({"status": 400}), b"Invalid To header")
        return super().send(userId, body)


def test_a_request_gmail_refuses_does_not_hold_up_the_other_invoices(tmp_path, capsys):
    service = Refusing({"m2": mail("second", b"Q"), "m1": mail("first", b"P")}, "manager.p001")
    assert go(tmp_path, service) == 1  # the pass says something is waiting
    assert (status(tmp_path, 1), status(tmp_path, 2)) == ("New", "Pending L1")
    assert "first.pdf  held until the next pass" in capsys.readouterr().out
    assert set(register.read(tmp_path)) == {"1", "2"}
    service.refused = "nobody"
    assert go(tmp_path, service) == 0 and status(tmp_path, 1) == "Pending L1"


def test_a_refused_next_level_request_does_not_stop_other_replies_being_read(tmp_path):
    service = Refusing({"m2": mail("second", b"Q"), "m1": mail("first", b"1")}, "regional.head")
    go(tmp_path, service)  # invoice 1: two levels; invoice 2: one
    service.reply("r1", "AP-1-L1", "Approved")
    service.reply("r2", "AP-2-L1", "Approved")
    assert go(tmp_path, service) == 1
    assert (status(tmp_path, 1), status(tmp_path, 2)) == ("Pending L1", "Approved")
    assert register.read(tmp_path)["2"]["Status"] == "Approved"
    service.refused = "nobody"
    assert go(tmp_path, service) == 0 and status(tmp_path, 1) == "Pending L2"  # the approval was not lost


# 10 ------------------------------------------------------------------------------------------------------
def test_a_property_taken_out_of_the_master_holds_only_its_own_invoice(tmp_path, capsys):
    masters, data = tmp_path / "masters", tmp_path / "data"
    shutil.copytree(MASTERS, masters)
    service = Mailbox({"m2": mail("second", b"Q"), "m1": mail("first", b"P")})
    go(data, service, masters=masters)
    properties = masters / "property_master.csv"
    properties.write_text("".join(line for line in properties.read_text().splitlines(True) if not line.startswith("P001,")))
    service.reply("r2", "AP-2-L1", "Approved")
    when = (datetime.now(timezone.utc) + timedelta(days=2, minutes=1)).isoformat()  # a reminder is due as well
    assert go(data, service, "--now", when, masters=masters) == 1
    assert (status(data, 1), status(data, 2)) == ("Pending L1", "Approved")
    assert "invoice 1  held until the next pass: Property P001 has no L1 approver in the property master" in capsys.readouterr().out


# 11 ------------------------------------------------------------------------------------------------------
def test_a_vendors_own_bracketed_number_in_the_subject_is_still_decided(tmp_path):
    asked = []
    service = Mailbox({"m1": raw("Rechnung [AP-2026-0412] Kessel & Sohn", attach=[("r.pdf", "application", "pdf", b"%PDF-1.4 1")])})
    main(["--data", str(tmp_path), "run"], connect=lambda secrets: gmail.Gmail(service),
         ask=lambda s, q: asked.append(s) or {"is_invoice": {"noul": 0.99}}, read=read_llm)
    assert len(asked) == 1 and status(tmp_path, 1) == "Pending L1"


# 12 ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("subtype, maintype", [("html", "text"), ("svg+xml", "image")])
def test_a_file_a_browser_would_run_is_only_offered_as_a_download(tmp_path, subtype, maintype):
    page = b"<html><script>fetch('/api/invoices')</script></html>"
    service = Mailbox({"m1": raw("Rechnung", attach=[("rechnung.html", maintype, subtype, page)])})
    for _ in range(3):  # read as text, or given up as unreadable: either way it gets a row and a page
        go(tmp_path, service, read=lambda document: GOOD)
    client = TestClient(create_app(tmp_path, web_build=tmp_path / "no-build"))
    response = client.get("/api/invoices/1/document")
    assert response.content == page and response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/invoices/1").json()["document_inline"] is False


def test_a_pdf_is_still_shown_in_the_page(tmp_path):
    go(tmp_path, Mailbox({"m1": mail("good", b"1")}))
    client = TestClient(create_app(tmp_path, web_build=tmp_path / "no-build"))
    response = client.get("/api/invoices/1/document")
    assert response.headers["content-type"] == "application/pdf" and response.headers["content-disposition"].startswith("inline")
    assert client.get("/api/invoices/1").json()["document_inline"] is True
