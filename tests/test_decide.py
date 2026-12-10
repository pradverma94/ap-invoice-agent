"""The decision step against a fake Decisions API: no network, no key."""
import pytest
import requests

from invoice_agent.__main__ import main
from invoice_agent.core import decide, gmail
from tests.test_gmail import FakeService, raw


def answering(probability, seen=None):
    def ask(state, questions):
        if seen is not None:
            seen.append((state, questions))
        return {"is_invoice": {"type": "noul", "noul": probability}}
    return ask


def mail(**kw):
    return gmail.parse(raw(**kw), "m", "t", 0)


@pytest.mark.parametrize("probability, is_invoice", [(0.97, True), (0.5, True), (0.49, False), (0, False)])
def test_the_threshold_turns_the_probability_into_invoice_or_not(probability, is_invoice):
    assert decide.decide(mail(), answering(probability)) == decide.Decision(is_invoice, probability)


@pytest.mark.parametrize("answers", [{}, {"is_invoice": {"type": "refusal"}}, {"is_invoice": {"noul": None}},
                                     {"is_invoice": {"noul": True}}, {"is_invoice": {"noul": "0.9"}}])
def test_no_usable_answer_counts_as_an_invoice(answers):
    assert decide.decide(mail(), lambda state, questions: answers) == decide.Decision(True, None)


def test_one_yes_no_question_is_asked_about_sender_subject_attachment_names_and_body():
    seen = []
    decide.decide(mail(attach=[("inv.pdf", "application", "pdf", b"%PDF secret bytes")]), answering(0.9, seen))
    (state, questions), = seen
    assert state == ("From: billing@vendor.test\nSubject: Invoice 4711\n"
                     "Attachments: inv.pdf (application/pdf)\n\nPlease find our invoice attached.")
    assert list(questions) == ["is_invoice"] and questions["is_invoice"]["type"] == "noul"


def test_a_long_body_is_cut_and_no_attachment_says_none():
    state = decide.state(mail(body="x" * 10_000))
    assert "Attachments: none" in state and state.count("x") == decide.BODY_LIMIT


def test_ask_openrouter_without_a_key_says_what_to_set(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(decide.NoKey, match="OPENROUTER_API_KEY"):
        decide.ask_openrouter("state", {})


def test_ask_openrouter_posts_model_state_and_questions_and_returns_the_answers(monkeypatch):
    class Response:
        def raise_for_status(self): pass
        def json(self): return {"answers": {"is_invoice": {"type": "noul", "noul": 0.8}}}
    sent = {}
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(requests, "post", lambda url, **kw: sent.update(url=url, **kw) or Response())
    assert decide.ask_openrouter("state", {"q": 1}) == {"is_invoice": {"type": "noul", "noul": 0.8}}
    assert sent["url"] == "https://openrouter.ai/api/alpha/decisions"
    assert sent["json"] == {"model": "openai/gpt-6-luna-decisions", "state": "state", "questions": {"q": 1}}
    assert sent["headers"] == {"Authorization": "Bearer test-key"}


def test_decide_command_prints_one_line_per_email_and_only_reads(capsys):
    service = FakeService({"m2": raw("Invoice B"), "m1": raw("Newsletter")})
    ask = lambda state, questions: {"is_invoice": {"noul": 0.96 if "Invoice B" in state else 0.02}}
    assert main(["decide"], connect=lambda secrets: gmail.Gmail(service), ask=ask) == 0
    out = capsys.readouterr().out
    assert "invoice      0.96  Invoice B  from billing@vendor.test" in out
    assert "not invoice  0.02  Newsletter  from billing@vendor.test" in out
    assert {r[0] for r in service.requests} == {"list", "get"}


def test_decide_command_when_the_api_fails_is_a_message_not_a_traceback(capsys):
    def ask(state, questions):
        raise requests.ConnectionError("no route")
    service = FakeService({"m1": raw()})
    assert main(["decide"], connect=lambda secrets: gmail.Gmail(service), ask=ask) == 1
    assert "The decision API could not be asked: no route" in capsys.readouterr().out
