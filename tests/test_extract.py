"""Step 5: extraction against a fake LLM: no network, no key."""
import base64
import json

import pytest
import requests

from invoice_agent.__main__ import main
from invoice_agent.core import extract, gmail, store
from invoice_agent.graph.build import build_email, build_invoice, thread
from invoice_agent.graph.state import Context
from tests.test_gmail import FakeService, raw

PDF, PNG = b"%PDF-1.4 invoice", b"\x89PNG logo"
GOOD = {"vendor_name": " Kessel & Sohn ", "invoice_number": "KS-88213", "invoice_date": "2026-11-20",
        "due_date": None, "payment_terms_days": 30, "currency": "eur", "net_amount": "4200.00",
        "tax_amount": "798.00", "total_amount": "4998.00", "iban": "DE89 3704 0044 0532 0130 00",
        "property_name": "Lindenhof Residences", "delivery_address": None, "document_type": "invoice"}


def decide_yes(state, questions):
    return {"is_invoice": {"noul": 0.99}}


def reader(seen=None):
    """A fake LLM: a PDF is the invoice above, anything else is not an invoice."""
    def read(document):
        if seen is not None:
            seen.append(document)
        return GOOD if document["type"] == "file" else {"document_type": "not_an_invoice", "vendor_name": "x"}
    return read


def recorded(tmp_path, attach, read):
    """A context whose record already holds one invoice email with these attachments."""
    ctx = Context(gmail.Gmail(FakeService({"m1": raw("Invoice", attach=attach)})), store.connect(tmp_path),
                  tmp_path, decide_yes, read)
    build_email(ctx).invoke({"gmail_id": "m1"})
    return ctx


def test_clean_keeps_what_fits_and_normalises_it():
    assert extract.clean(GOOD) == {**GOOD, "vendor_name": "Kessel & Sohn", "currency": "EUR",
                                   "iban": "DE89370400440532013000"}


@pytest.mark.parametrize("field, value", [
    ("invoice_date", "20.11.2026"), ("due_date", "2026-13-01"), ("total_amount", "4998.00 EUR"),
    ("net_amount", "4,200.00"), ("tax_amount", 798), ("currency", "Euro"), ("iban", "not an iban"),
    ("payment_terms_days", "30"), ("payment_terms_days", -1), ("document_type", "receipt"),
    ("vendor_name", "   "), ("invoice_number", 88213)])
def test_a_value_of_the_wrong_shape_becomes_blank_not_a_guess(field, value):
    assert extract.clean({**GOOD, field: value})[field] is None


def test_not_an_invoice_carries_no_fields_and_a_missing_key_is_blank():
    out = extract.clean({"document_type": "not_an_invoice", "vendor_name": "x", "total_amount": "1.00"})
    assert out["document_type"] == "not_an_invoice" and all(v is None for k, v in out.items() if k != "document_type")
    assert set(extract.clean({})) == set(extract.SCHEMA["properties"]) and not any(extract.clean({}).values())


def test_a_pdf_goes_as_a_file_an_image_as_an_image_and_text_as_text():
    encoded = base64.standard_b64encode(PDF).decode()
    assert extract.part(PDF, "application/pdf", "a.pdf")["file"]["file_data"] == f"data:application/pdf;base64,{encoded}"
    assert extract.part(PDF, "application/octet-stream", "A.PDF")["type"] == "file"  # a PDF sent with a vague type
    assert extract.part(PNG, "image/png", "logo.png")["image_url"]["url"].startswith("data:image/png;base64,")
    assert extract.part(b"day,hours\nMon,8", "text/csv", "h.csv") == {"type": "text", "text": "File h.csv:\nday,hours\nMon,8"}
    assert len(extract.part(b"x" * 50_000, "text/plain", "big.txt")["text"]) == len("File big.txt:\n") + extract.TEXT_LIMIT


def test_a_file_type_the_llm_does_not_take_is_unreadable_and_is_never_sent():
    with pytest.raises(extract.Unreadable, match="application/zip"):
        extract.extract(b"PK", "application/zip", "a.zip", ask=lambda document: pytest.fail("sent"))


def test_ask_openrouter_sends_the_schema_and_returns_the_object(monkeypatch):
    class Response:
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"message": {"content": json.dumps(GOOD)}}]}
    sent = {}
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("EXTRACT_MODEL", raising=False)
    monkeypatch.setattr(requests, "post", lambda url, **kw: sent.update(url=url, **kw) or Response())
    assert extract.ask_openrouter({"type": "text", "text": "doc"}) == GOOD
    body = sent["json"]
    assert sent["url"] == "https://openrouter.ai/api/v1/chat/completions" and body["model"] == "openai/gpt-5.4-mini"
    assert body["messages"][1]["content"][0] == {"type": "text", "text": "doc"}
    assert body["response_format"]["json_schema"]["schema"] == extract.SCHEMA and body["reasoning"] == {"effort": "low"}


@pytest.mark.parametrize("content", ["not json", "[1, 2]", None])
def test_an_answer_that_is_not_a_json_object_is_unreadable(monkeypatch, content):
    class Response:
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"message": {"content": content}}]}
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(requests, "post", lambda url, **kw: Response())
    with pytest.raises(extract.Unreadable):
        extract.ask_openrouter({"type": "text", "text": "doc"})


def test_ask_openrouter_without_a_key_says_what_to_set(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(extract.NoKey, match="OPENROUTER_API_KEY"):
        extract.ask_openrouter({})


def test_each_attachment_is_read_on_its_own_and_stored(tmp_path):
    seen = []
    ctx = recorded(tmp_path, [("a.pdf", "application", "pdf", PDF), ("b.pdf", "application", "pdf", PDF + b"2"),
                              ("logo.png", "image", "png", PNG)], reader(seen))
    graph = build_invoice(ctx)
    assert store.to_process(ctx.db) == [1, 2, 3]
    states = [graph.invoke({"invoice_id": i}, thread(i)) for i in store.to_process(ctx.db)]
    assert [s["status"] for s in states] == ["Needs review", "Needs review", "Not an invoice"]  # no master data
    assert [d["type"] for d in seen] == ["file", "file", "image_url"]  # one call per file
    assert [s["fields"]["document_type"] for s in states] == ["invoice", "invoice", "not_an_invoice"]
    assert states[0]["fields"]["invoice_number"] == "KS-88213" and states[2]["fields"]["vendor_name"] is None
    rows = ctx.db.execute("SELECT invoice_id, attempts, fields, error FROM extractions ORDER BY 1").fetchall()
    assert [(r[0], r[1], json.loads(r[2])["document_type"], r[3]) for r in rows] == [
        (1, 0, "invoice", None), (2, 0, "invoice", None), (3, 0, "not_an_invoice", None)]
    assert store.to_process(ctx.db) == []  # read once, never again


def test_an_unreadable_file_is_tried_three_times_then_left_for_a_person(tmp_path):
    def read(document):
        raise extract.Unreadable("The LLM did not return valid JSON")
    ctx = recorded(tmp_path, [("a.pdf", "application", "pdf", PDF)], read)
    graph = build_invoice(ctx)
    for attempt in (1, 2, 3):
        assert store.to_process(ctx.db) == [1]
        state = graph.invoke({"invoice_id": 1}, thread(1))
        assert state["error"] == "The LLM did not return valid JSON" and state["exhausted"] == (attempt == 3)
        assert tuple(ctx.db.execute("SELECT attempts, fields, error FROM extractions").fetchone()) == (
            attempt, None, "The LLM did not return valid JSON")
    assert state["status"] == "Needs review" and "could not be read automatically" in state["flag_reason"]
    assert store.to_process(ctx.db) == []


def test_a_reading_after_a_failure_clears_the_error(tmp_path):
    ctx = recorded(tmp_path, [("a.pdf", "application", "pdf", PDF)], reader())
    store.count_failure(ctx.db, 1, "earlier")
    build_invoice(ctx).invoke({"invoice_id": 1}, thread(1))
    assert tuple(ctx.db.execute("SELECT attempts, error FROM extractions").fetchone()) == (1, None)


def run(tmp_path, service, read):
    return main(["--data", str(tmp_path), "run"], connect=lambda secrets: gmail.Gmail(service),
                ask=decide_yes, read=read)


def test_run_reads_the_attachments_and_a_second_run_reads_nothing(tmp_path, capsys):
    service = FakeService({"m1": raw("Invoice", attach=[("a.pdf", "application", "pdf", PDF),
                                                        ("logo.png", "image", "png", PNG),
                                                        ("a.zip", "application", "zip", b"PK")])})
    assert run(tmp_path, service, reader()) == 0
    out = capsys.readouterr().out
    assert "    a.pdf  invoice  Kessel & Sohn  KS-88213  EUR 4998.00  -> Pending L1" in out
    assert "    logo.png  -> Not an invoice" in out
    assert "    a.zip  could not be read: A application/zip file cannot be read automatically  -> will be tried again" in out
    assert "3 attachments processed; 1 Pending L1; 1 Not an invoice; 1 will be tried again" in out
    seen = []
    assert run(tmp_path, service, reader(seen)) == 0  # only the zip is still open: its second attempt
    assert seen == [] and "1 attachments processed; 1 will be tried again" in capsys.readouterr().out
    assert run(tmp_path, service, reader(seen)) == 0  # third attempt: given up and flagged
    out = capsys.readouterr().out
    assert "-> Needs review" in out and "The file could not be read automatically: read it by hand" in out
    assert run(tmp_path, service, reader(seen)) == 0
    assert "0 attachments processed" in capsys.readouterr().out


def test_a_failed_call_stops_the_run_and_is_not_counted_as_a_failed_reading(tmp_path, capsys):
    def down(document):
        raise requests.ConnectionError("no route")
    service = FakeService({"m1": raw("Invoice", attach=[("a.pdf", "application", "pdf", PDF)])})
    assert run(tmp_path, service, down) == 1
    assert "The LLM could not be asked: no route" in capsys.readouterr().out
    db = store.connect(tmp_path)
    assert db.execute("SELECT count(*) FROM extractions").fetchone()[0] == 0 and store.to_process(db) == [1]
    assert run(tmp_path, service, reader()) == 0
    assert "1 attachments processed; 1 Pending L1" in capsys.readouterr().out
