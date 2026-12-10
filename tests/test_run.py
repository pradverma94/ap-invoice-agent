"""Step 3: the record and the run command, against a fake Gmail and a fake Decisions API."""
import requests

from invoice_agent.__main__ import main
from invoice_agent.core import gmail, store
from tests.test_gmail import FakeService, raw


def ask(state, questions):
    return {"is_invoice": {"noul": 0.96 if "Invoice" in state else 0.02}}


def run(tmp_path, service, ask=ask, *extra):
    return main(["--data", str(tmp_path), "run", *extra], connect=lambda secrets: gmail.Gmail(service), ask=ask,
                read=lambda document: {})


def test_run_records_each_new_email_oldest_first(tmp_path, capsys):
    service = FakeService({"m2": raw("Newsletter"), "m1": raw("Invoice A")})  # newest first, as Gmail lists
    assert run(tmp_path, service) == 0
    out = capsys.readouterr().out
    assert out.index("Invoice A") < out.index("Newsletter")
    assert "2 new emails: 1 invoice, 1 not invoice" in out
    rows = store.connect(tmp_path).execute("SELECT * FROM emails ORDER BY gmail_id").fetchall()
    assert [(r["gmail_id"], r["thread_id"], r["subject"], r["is_invoice"], r["probability"]) for r in rows] == [
        ("m1", "thread-m1", "Invoice A", 1, 0.96), ("m2", "thread-m2", "Newsletter", 0, 0.02)]
    assert rows[0]["sender"] == "billing@vendor.test" and rows[0]["received_at"] and rows[0]["decided_at"]


def test_a_second_run_decides_nothing_and_fetches_nothing(tmp_path, capsys):
    service = FakeService({"m2": raw("Newsletter"), "m1": raw("Invoice A")})
    run(tmp_path, service)
    service.requests.clear()
    asked = []
    assert run(tmp_path, service, lambda s, q: asked.append(s)) == 0
    assert "0 new emails" in capsys.readouterr().out
    assert asked == [] and [r[0] for r in service.requests] == ["list"]


def test_only_the_email_that_arrived_since_is_decided(tmp_path, capsys):
    run(tmp_path, FakeService({"m1": raw("Invoice A")}))
    capsys.readouterr()
    run(tmp_path, FakeService({"m2": raw("Invoice B"), "m1": raw("Invoice A")}))
    out = capsys.readouterr().out
    assert "Invoice B" in out and "Invoice A" not in out and "1 new emails: 1 invoice, 0 not invoice" in out


def test_the_limit_takes_the_oldest_and_says_how_many_wait(tmp_path, capsys):
    service = FakeService({"m3": raw("Invoice C"), "m2": raw("Invoice B"), "m1": raw("Invoice A")})
    run(tmp_path, service, ask, "--limit", "2")
    out = capsys.readouterr().out
    assert "Invoice A" in out and "Invoice B" in out and "Invoice C" not in out and "1 more waiting" in out
    run(tmp_path, service, ask, "--limit", "2")
    assert "Invoice C" in capsys.readouterr().out


def test_a_failed_decision_is_not_recorded_and_the_next_run_retries_it(tmp_path, capsys):
    def failing(state, questions):
        if "Invoice B" in state:
            raise requests.ConnectionError("no route")
        return ask(state, questions)
    service = FakeService({"m2": raw("Invoice B"), "m1": raw("Invoice A")})
    assert run(tmp_path, service, failing) == 1
    assert "Stopped after 1 emails" in capsys.readouterr().out
    db = store.connect(tmp_path)
    assert store.seen(db, "m1") and not store.seen(db, "m2")
    assert run(tmp_path, service) == 0
    assert "1 new emails: 1 invoice" in capsys.readouterr().out and store.seen(db, "m2")


def test_no_usable_answer_is_recorded_as_an_invoice_without_a_probability(tmp_path):
    run(tmp_path, FakeService({"m1": raw("Odd")}), lambda s, q: {})
    row = store.connect(tmp_path).execute("SELECT is_invoice, probability FROM emails").fetchone()
    assert tuple(row) == (1, None)


def test_skipped_lists_only_the_not_invoice_emails_and_needs_no_gmail(tmp_path, capsys):
    run(tmp_path, FakeService({"m2": raw("Newsletter"), "m1": raw("Invoice A")}))
    capsys.readouterr()
    assert main(["--data", str(tmp_path), "--secrets", str(tmp_path / "none"), "skipped"]) == 0
    out = capsys.readouterr().out
    assert "not invoice  0.02  Newsletter  from billing@vendor.test" in out
    assert "Invoice A" not in out and "1 emails recorded as not invoice" in out
