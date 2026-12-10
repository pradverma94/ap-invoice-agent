"""Step 4: the mail graph and the saved originals, against a fake Gmail and a fake Decisions API."""
import hashlib
from email.message import EmailMessage

from invoice_agent.__main__ import main
from invoice_agent.core import attachments, gmail, store
from invoice_agent.core.gmail import Attachment
from invoice_agent.graph.build import build_email
from invoice_agent.graph.state import Context
from tests.test_gmail import FakeService, raw

PDF, JPG = b"%PDF-1.4 invoice", b"\xff\xd8 scan"


def ask(state, questions):
    return {"is_invoice": {"noul": 0.96 if "Invoice" in state else 0.02}}


def context(tmp_path, mails, ask=ask):
    return Context(gmail.Gmail(FakeService(mails)), store.connect(tmp_path), tmp_path, ask)


def invoices(ctx):
    return [tuple(r) for r in ctx.db.execute("SELECT gmail_id, filename, content_type, document FROM invoices")]


def test_an_original_is_saved_under_the_hash_of_its_content(tmp_path):
    digest = hashlib.sha256(PDF).hexdigest()
    assert attachments.save(tmp_path, Attachment("Inv.PDF", "application/pdf", PDF)) == (
        digest, f"originals/{digest}.pdf")
    assert attachments.save(tmp_path, Attachment("copy.pdf", "application/pdf", PDF))[1] == f"originals/{digest}.pdf"
    assert [(p.name, p.read_bytes()) for p in (tmp_path / "originals").iterdir()] == [(f"{digest}.pdf", PDF)]


def test_the_graph_is_fetch_is_invoice_split_record(tmp_path):
    graph = build_email(context(tmp_path, {})).get_graph()
    assert set(graph.nodes) == {"__start__", "fetch", "is_invoice", "split", "record", "__end__"}
    assert {(e.source, e.target) for e in graph.edges} == {
        ("__start__", "fetch"), ("fetch", "is_invoice"), ("is_invoice", "split"), ("is_invoice", "record"),
        ("split", "record"), ("record", "__end__")}


def test_every_attachment_of_an_invoice_email_is_kept_whatever_its_type(tmp_path):
    m = EmailMessage()
    m["From"], m["Subject"] = "a@b.test", "Invoice A"
    m.set_content("attached")
    m.add_attachment(b"logo", maintype="image", subtype="png", filename="logo.png", disposition="inline")
    m.add_attachment(PDF, maintype="application", subtype="pdf", filename="a.pdf")
    m.add_attachment(JPG, maintype="image", subtype="jpeg", filename="b.jpg")
    m.add_attachment(b"a,b", maintype="text", subtype="csv", filename="hours.csv")
    ctx = context(tmp_path, {"m1": m.as_bytes()})
    build_email(ctx).invoke({"gmail_id": "m1"})
    a = hashlib.sha256(PDF).hexdigest()
    assert [i[1:3] for i in invoices(ctx)] == [("logo.png", "image/png"), ("a.pdf", "application/pdf"),
                                               ("b.jpg", "image/jpeg"), ("hours.csv", "text/csv")]
    assert invoices(ctx)[1] == ("m1", "a.pdf", "application/pdf", f"originals/{a}.pdf")
    assert len(list((tmp_path / "originals").iterdir())) == 4 and store.seen(ctx.db, "m1")


def test_a_not_invoice_email_skips_split_and_saves_nothing(tmp_path):
    ctx = context(tmp_path, {"m1": raw("Newsletter", attach=[("promo.pdf", "application", "pdf", PDF)])})
    state = build_email(ctx).invoke({"gmail_id": "m1"})
    assert "invoices" not in state and invoices(ctx) == [] and not (tmp_path / "originals").exists()
    assert store.seen(ctx.db, "m1")


def test_an_invoice_email_without_an_attachment_is_recorded_with_no_invoices(tmp_path):
    ctx = context(tmp_path, {"m1": raw("Invoice in the body")})
    build_email(ctx).invoke({"gmail_id": "m1"})
    assert store.seen(ctx.db, "m1") and invoices(ctx) == []


def test_run_prints_every_attachment_and_a_second_run_adds_nothing(tmp_path, capsys):
    service = FakeService({"m1": raw("Invoice A", attach=[("a.pdf", "application", "pdf", PDF),
                                                          ("hours.csv", "text", "csv", b"a,b")])})
    args = (["--data", str(tmp_path), "run"],)
    kw = dict(connect=lambda secrets: gmail.Gmail(service), ask=ask, read=lambda document: {})
    assert main(*args, **kw) == 0
    out = capsys.readouterr().out
    assert f"    attachment  a.pdf  saved as originals/{hashlib.sha256(PDF).hexdigest()}.pdf" in out
    assert f"    attachment  hours.csv  saved as originals/{hashlib.sha256(b'a,b').hexdigest()}.csv" in out
    assert "1 new emails: 1 invoice, 0 not invoice; 2 attachments recorded" in out
    assert main(*args, **kw) == 0
    assert "0 new emails" in capsys.readouterr().out
    assert store.connect(tmp_path).execute("SELECT count(*) FROM invoices").fetchone()[0] == 2
