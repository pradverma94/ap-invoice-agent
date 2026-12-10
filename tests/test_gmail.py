"""The Gmail service against a fake Google service object: no network, no sign-in."""
import base64
from email.message import EmailMessage

import pytest

from invoice_agent.__main__ import main
from invoice_agent.core import gmail


class Call:
    def __init__(self, result):
        self.result = result

    def execute(self):
        return self.result


class FakeService:
    """Answers users().messages().list / get and users().getProfile like Google's client, from a dict of
    {gmail id: raw bytes}, newest first, `page_size` ids per page."""
    def __init__(self, mails: dict[str, bytes], page_size=100):
        self.mails, self.page_size, self.requests, self.sent = mails, page_size, [], []

    def users(self):
        return self

    def messages(self):
        return self

    def getProfile(self, userId):
        return Call({"emailAddress": "ap-test@gmail.com"})

    def list(self, userId, q, pageToken, maxResults):
        self.requests.append(("list", q, pageToken, maxResults))
        ids = list(self.mails)
        start = int(pageToken or 0)
        size = min(self.page_size, maxResults)
        page = {"messages": [{"id": i} for i in ids[start:start + size]]} if ids[start:start + size] else {}
        if start + size < len(ids):
            page["nextPageToken"] = str(start + size)
        return Call(page)

    def send(self, userId, body):
        n = len(self.sent) + 1
        self.sent.append(gmail.parse(base64.urlsafe_b64decode(body["raw"]), f"sent-{n}",
                                     body.get("threadId") or f"thread-sent-{n}", 0))
        return Call({"id": f"sent-{n}", "threadId": self.sent[-1].thread_id})

    def get(self, userId, id, format):
        self.requests.append(("get", id, format))
        return Call({"id": id, "threadId": f"thread-{id}", "internalDate": "1796027640000",
                     "raw": base64.urlsafe_b64encode(self.mails[id]).decode()})


def raw(subject="Invoice 4711", sender="Billing <Billing@Vendor.test>", date="Mon, 30 Nov 2026 08:14:00 +0100",
        body="Please find our invoice attached.", attach=(), headers=()) -> bytes:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, "AP Team <ap-test@gmail.com>, second@x.test", subject
    m["Message-ID"] = "<abc@vendor.test>"
    if date:
        m["Date"] = date
    for name, value in headers:
        m[name] = value
    m.set_content(body)
    for filename, maintype, subtype, data in attach:
        m.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    return m.as_bytes()


def test_address_is_the_signed_in_mailbox():
    assert gmail.Gmail(FakeService({})).address() == "ap-test@gmail.com"


def test_fetch_reads_headers_body_and_attachments():
    service = FakeService({"m1": raw(attach=[("inv.pdf", "application", "pdf", b"%PDF-1.4 x"),
                                             ("scan.jpg", "image", "jpeg", b"\xff\xd8 y")])})
    mail = gmail.Gmail(service).fetch("m1")
    assert (mail.gmail_id, mail.thread_id, mail.message_id) == ("m1", "thread-m1", "<abc@vendor.test>")
    assert (mail.sender, mail.to) == ("billing@vendor.test", ["ap-test@gmail.com", "second@x.test"])
    assert (mail.subject, mail.text) == ("Invoice 4711", "Please find our invoice attached.")
    assert mail.received_at == "2026-11-30T08:34:00+00:00"  # Gmail's receive time, not the Date header
    assert [(a.filename, a.content_type, a.data) for a in mail.attachments] == [
        ("inv.pdf", "application/pdf", b"%PDF-1.4 x"), ("scan.jpg", "image/jpeg", b"\xff\xd8 y")]
    assert service.requests == [("get", "m1", "raw")]


def test_received_at_is_gmails_time_even_without_a_date_header():
    assert gmail.parse(raw(date=None), "m", "t", 1796027640000).received_at == "2026-11-30T08:34:00+00:00"


def test_references_are_the_message_ids_this_mail_answers():
    assert gmail.parse(raw(), "m", "t", 0).references == []
    mail = gmail.parse(raw(headers=[("In-Reply-To", "<b@x.test>"), ("References", "<a@x.test> <b@x.test>")]),
                       "m", "t", 0)
    assert mail.references == ["<b@x.test>", "<a@x.test>", "<b@x.test>"]


def test_an_image_shown_in_the_body_is_marked_inline():
    m = EmailMessage()
    m["From"] = "a@b.test"
    m.set_content("see below")
    m.add_attachment(b"logo", maintype="image", subtype="png", filename="logo.png", disposition="inline")
    m.add_attachment(b"%PDF", maintype="application", subtype="pdf", filename="inv.pdf")
    assert [(a.filename, a.inline) for a in gmail.parse(m.as_bytes(), "m", "t", 0).attachments] == [
        ("logo.png", True), ("inv.pdf", False)]


def test_the_body_is_not_an_attachment_and_an_html_only_mail_has_no_text():
    assert gmail.parse(raw(), "m", "t", 0).attachments == []
    m = EmailMessage()
    m["From"] = "a@b.test"
    m.set_content("<p>hello</p>", subtype="html")
    mail = gmail.parse(m.as_bytes(), "m", "t", 0)
    assert (mail.text, mail.attachments, mail.subject, mail.to) == ("", [], "", [])


def test_search_returns_ids_newest_first_and_passes_the_query():
    service = FakeService({"m3": b"", "m2": b"", "m1": b""})
    assert gmail.Gmail(service).search("has:attachment") == ["m3", "m2", "m1"]
    assert service.requests == [("list", "has:attachment", None, 50)]


def test_search_follows_pages_and_stops_at_the_limit():
    service = FakeService({f"m{n}": b"" for n in range(7)}, page_size=3)
    box = gmail.Gmail(service)
    assert box.search("q", limit=5) == ["m0", "m1", "m2", "m3", "m4"]
    assert box.search("q", limit=50) == [f"m{n}" for n in range(7)]


def test_search_with_no_match_is_empty():
    assert gmail.Gmail(FakeService({})).search("q") == []


def test_connect_without_a_token_says_how_to_sign_in(tmp_path):
    with pytest.raises(gmail.NotSignedIn, match="python -m invoice_agent gmail-auth"):
        gmail.connect(tmp_path)


def test_sign_in_without_the_client_file_says_where_to_put_it(tmp_path):
    with pytest.raises(gmail.NotSignedIn, match="credentials.json"):
        gmail.sign_in(tmp_path)


def test_gmail_check_prints_the_mailbox_and_changes_nothing(capsys):
    service = FakeService({"m2": raw("Invoice B", attach=[("b.pdf", "application", "pdf", b"12345")]),
                           "m1": raw("Newsletter")})
    assert main(["gmail-check", "--limit", "5"], connect=lambda secrets: gmail.Gmail(service)) == 0
    out = capsys.readouterr().out
    assert "Mailbox: ap-test@gmail.com" in out
    assert out.index("Invoice B") < out.index("Newsletter")
    assert "attachment  b.pdf  application/pdf  5 bytes" in out
    assert '2 emails match "newer_than:30d"' in out
    assert {r[0] for r in service.requests} == {"list", "get"}  # only reads


def test_gmail_check_when_not_signed_in_is_a_message_not_a_traceback(tmp_path, capsys):
    assert main(["--secrets", str(tmp_path), "gmail-check"]) == 1
    assert "Not signed in to Gmail yet" in capsys.readouterr().out
