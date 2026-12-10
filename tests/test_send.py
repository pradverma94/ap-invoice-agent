"""Step 10: approval requests and alerts go out through Gmail, once each. Fake Gmail and LLM."""
import base64

from invoice_agent.__main__ import main
from invoice_agent.core import gmail, register, store, validate
from tests.test_fixes import BAD, mail, read_llm, type_in
from tests.test_gmail import Call, FakeService, raw
from tests.test_validate import GOOD, PROPERTIES, VENDORS


class Mailbox(FakeService):
    """A fake Gmail where a sent email also arrives (the approvers are plus-addresses of the mailbox) and
    `in:sent subject:"X"` finds the sent emails with X in the subject."""
    def send(self, userId, body):
        call = super().send(userId, body)
        stamped = f"Message-ID: <{call.result['id']}@mail.gmail.test>\r\n".encode() + base64.urlsafe_b64decode(body["raw"])
        self.mails = {call.result["id"]: stamped, **self.mails}
        return call

    def reply(self, gmail_id, reference, body, sender="ap-test@gmail.com", subject=None):
        """Someone uses Reply on the request the agent sent under this reference: Gmail puts the answer in
        the request's conversation."""
        request = next(m for m in self.sent if m.subject.endswith(f"[{reference}]"))
        self.threads = getattr(self, "threads", {}) | {gmail_id: request.thread_id}
        self.mails = {gmail_id: raw(subject or f"Re: Approval needed [{reference}]", sender=sender, body=body), **self.mails}

    def get(self, userId, id, format):
        call = super().get(userId, id, format)
        call.result["threadId"] = getattr(self, "threads", {}).get(id, call.result["threadId"])
        return call

    def list(self, userId, q, pageToken, maxResults):
        if q.startswith("in:sent"):
            wanted = q.split('"')[1]
            return Call({"messages": [{"id": f"sent-{n}"} for n, m in enumerate(self.sent, 1) if wanted in m.subject + m.text]})
        if q.startswith("subject:"):
            assert " after:" in q  # replies are only looked for after their request
            wanted = q.split('"')[1]
            return Call({"messages": [{"id": i} for i, m in self.mails.items()
                                      if wanted in gmail.parse(m, "", "", 0).subject]})
        return super().list(userId, q, pageToken, maxResults)


def run(tmp_path, service, *flags):
    return main(["--data", str(tmp_path), "run", *flags], connect=lambda secrets: gmail.Gmail(service),
                ask=lambda s, q: {"is_invoice": {"noul": 0.99}}, read=read_llm)


def test_a_clean_invoice_is_sent_to_its_first_approver_with_the_original_and_becomes_pending(tmp_path):
    service = Mailbox({"m1": mail("good", b"1")})
    assert run(tmp_path, service) == 0
    [sent] = service.sent
    assert sent.to == ["ap-test+manager.p002@gmail.com"]
    assert sent.subject == ("Approval needed (L1 of 2): invoice KS-88213, Kessel & Sohn Heizungstechnik KG, "
                            "EUR 4,998.00 [AP-1-L1]")
    for text in ("Vendor:         Kessel & Sohn Heizungstechnik KG (V002)", "Due date:       2026-12-20",
                 "Property:       Rheinblick Tower (P002)", "Total:          EUR 4,998.00", "Register row:   ID 1",
                 "Reply to this email with APPROVE, or with REJECT and the reason."):
        assert text in sent.text
    assert [(a.filename, a.content_type, a.data[:8]) for a in sent.attachments] == [("good.pdf", "application/pdf", b"%PDF-1.4")]
    row = register.read(tmp_path)["1"]
    assert (row["Status"], row["Current Approver"], row["Approval Levels"]) == ("Pending L1", "ap-test+manager.p002@gmail.com", 2)
    assert tuple(store.outgoing(store.connect(tmp_path), "AP-1-L1"))[:6] == (
        "AP-1-L1", 1, "ap-test+manager.p002@gmail.com", sent.subject[:-10], "sent-1", "thread-sent-1")


def test_more_runs_send_nothing_more_and_the_agents_own_email_is_not_taken_in_as_an_invoice(tmp_path, capsys):
    service = Mailbox({"m1": mail("good", b"1")})
    run(tmp_path, service)
    capsys.readouterr()
    assert run(tmp_path, service) == 0 and run(tmp_path, service) == 0
    assert len(service.sent) == 1 and "0 new emails" in capsys.readouterr().out
    assert store.connect(tmp_path).execute("SELECT count(*) FROM emails").fetchone()[0] == 1


def test_a_dry_run_prints_the_email_sends_nothing_and_leaves_the_invoice_new(tmp_path, capsys):
    service = Mailbox({"m2": mail("bad", b"2"), "m1": mail("good", b"1")})
    assert run(tmp_path, service, "--dry-run") == 0
    out = capsys.readouterr().out
    assert service.sent == [] and store.outgoing(store.connect(tmp_path), "AP-1-L1") is None
    assert "[dry run, not sent]  To: ap-test+manager.p002@gmail.com" in out
    assert "EUR 4,998.00 [AP-1-L1]\n" in out and "Subject: Approval needed (L1 of 2): invoice KS-88213" in out and "attached: good.pdf (17 bytes)" in out
    assert "[dry run, not sent]  To: ap-test+ap@gmail.com" in out and "Subject: Invoice needs review" in out
    assert register.read(tmp_path)["1"]["Status"] == "New"
    assert run(tmp_path, service) == 0  # the real run sends what the dry run showed
    assert [m.to for m in service.sent] == [["ap-test+manager.p002@gmail.com"], ["ap-test+ap@gmail.com"]]
    assert register.read(tmp_path)["1"]["Status"] == "Pending L1"


def test_a_run_that_died_after_sending_does_not_send_again(tmp_path):
    service = Mailbox({"m1": mail("good", b"1")})
    run(tmp_path, service)
    db = store.connect(tmp_path)
    with db:  # as if the run had stopped between Gmail's answer and the record
        db.execute("UPDATE outbox SET gmail_id = NULL, thread_id = NULL, sent_at = NULL")
        db.execute("UPDATE statuses SET status = 'New'")
    assert run(tmp_path, service) == 0
    assert len(service.sent) == 1 and db.execute("SELECT count(*) FROM invoices").fetchone()[0] == 1
    assert tuple(store.outgoing(db, "AP-1-L1"))[4:6] == ("sent-1", "thread-sent-1")
    assert store.status(db, 1)["status"] == "Pending L1"


def test_a_flagged_invoice_alerts_the_ap_team_once_with_the_reasons(tmp_path, capsys):
    service = Mailbox({"m1": mail("bad", b"2")})
    run(tmp_path, service)
    assert "invoice 1  alert sent to ap-test+ap@gmail.com" in capsys.readouterr().out
    run(tmp_path, service)
    [sent] = service.sent
    assert sent.to == ["ap-test+ap@gmail.com"] and sent.attachments == []
    assert sent.subject == "Invoice needs review: Kessel & Sohn Heizungstechnik KG KS-2 [AP-1-REVIEW]"
    assert "  - Total 5,000.00 does not equal Net 4,200.00 + Tax 798.00" in sent.text and "Register row:   ID 1" in sent.text
    assert register.read(tmp_path)["1"]["Status"] == "Needs review"


def test_an_invoice_corrected_in_the_register_is_sent_for_approval_in_the_same_pass(tmp_path):
    service = Mailbox({"m1": mail("bad", b"2")})
    run(tmp_path, service)
    type_in(tmp_path, "1", "Tax", 800)
    run(tmp_path, service)
    assert [m.subject.split("[")[1] for m in service.sent] == ["AP-1-REVIEW]", "AP-1-L1]"]
    assert "Tax:            EUR 800.00" in service.sent[1].text


def test_a_level_without_an_approver_is_flagged_and_not_sent():
    properties = [{**p, "l2_approver": " "} for p in PROPERTIES]
    result = validate.validate(GOOD, VENDORS, properties, lambda key, vendor_code: [])
    assert (result["status"], result["flag_reason"]) == ("Needs review", "Property P002 has no L2 approver in the property master")
    assert validate.validate({**GOOD, "net_amount": "100.00", "tax_amount": "19.00", "total_amount": "119.00"},
                             VENDORS, properties, lambda key, vendor_code: [])["status"] == "New"  # L1 only


def test_an_unreadable_file_still_gets_its_alert(tmp_path):
    service = Mailbox({"m1": raw("Invoice", attach=[("scan.zip", "application", "zip", b"PK")])})
    for _ in range(3):
        run(tmp_path, service)
    [sent] = service.sent
    assert sent.subject == "Invoice needs review: scan.zip [AP-1-REVIEW]" and "read it by hand" in sent.text


def test_an_email_with_the_agents_reference_is_never_an_invoice_email_and_the_api_is_not_asked(tmp_path, capsys):
    service = Mailbox({"m1": raw("Re: Approval needed (L1 of 2): invoice KS-1 [AP-1-L1]",
                                 attach=[("good.pdf", "application", "pdf", b"%PDF-1.4 1")])})
    assert main(["--data", str(tmp_path), "run"], connect=lambda secrets: gmail.Gmail(service),
                ask=lambda s, q: 1 / 0, read=read_llm) == 0
    assert "not invoice  no usable answer  Re: Approval needed" in capsys.readouterr().out
    assert store.connect(tmp_path).execute("SELECT count(*) FROM invoices").fetchone()[0] == 0
