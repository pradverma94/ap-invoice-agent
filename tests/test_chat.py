"""Step 13: the chat assistant. Its tools are tested on a real record; the LLM is a fake that calls them."""
import json
import sqlite3

import pytest

from invoice_agent.__main__ import main
from invoice_agent.core import chat, store
from invoice_agent.graph.build import MAX_ROUNDS, build_chat
from tests.test_replies import Case


@pytest.fixture
def record(tmp_path):
    """Invoice 1: two levels, L1 approved, waiting for L2. Invoice 2: flagged (total mismatch)."""
    from tests.test_fixes import mail
    case = Case(tmp_path, b"1")
    case.answer("AP-1-L1", "approve")
    case.service.mails = {"m2": mail("bad", b"2"), **case.service.mails}
    case.run()
    return chat.open_record(tmp_path)


def test_the_record_is_opened_read_only(record):
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        record.execute("UPDATE statuses SET status = 'Approved'")


def test_summary_counts_and_sums_per_status(record):
    assert chat.summary(record) == {"invoices": 2, "by_status": {
        "Pending L2": {"count": 1, "totals": {"EUR": "4998.00"}}, "Needs review": {"count": 1, "totals": {"EUR": "5000.00"}}}}
    assert chat.list_invoices(record, vendor="100%_")["count"] == 0  # % and _ are text, not wildcards


def test_list_invoices_filters(record):
    ids = lambda **filters: [i["id"] for i in chat.list_invoices(record, **filters)["invoices"]]
    assert ids() == [2, 1] and ids(status="needs review") == [2] and ids(vendor="kessel") == [2, 1]
    assert ids(vendor="V002", property="P002", min_total=4999) == [2] and ids(invoice_number="88213") == [1]
    assert ids(max_total=10) == [] and ids(vendor="nobody") == []
    assert chat.list_invoices(record, status="Needs review")["invoices"][0]["flag_reason"].startswith("Total 5,000.00")


def test_get_invoice_and_approval_trail(record):
    one = chat.get_invoice(record, 1)
    assert (one["status"], one["file"], one["email"]["subject"], one["fields"]["iban"]) == (
        "Pending L2", "inv.pdf", "inv", "DE89370400440532013000")
    events = chat.approval_trail(record, 1)["events"]
    assert sorted((e["event"], e.get("reference") or e["answer"]) for e in events) == [
        ("reply", "approve"), ("sent", "AP-1-L1"), ("sent", "AP-1-L2")]
    reply = next(e for e in events if e["event"] == "reply")
    assert (reply["level"], reply["approver"], reply["sent_from"]) == (1, "ap-test+manager.p002@gmail.com", "ap-test@gmail.com")
    assert chat.get_invoice(record, 99) == chat.approval_trail(record, 99) == {"error": "No invoice with ID 99"}


@pytest.mark.parametrize("name, arguments, error", [
    ("delete_invoice", "{}", "There is no tool delete_invoice"),
    ("get_invoice", '{"id": 1}', "Bad arguments for get_invoice"),
    ("get_invoice", "not json", "Bad arguments for get_invoice"),
    ("list_invoices", '{"min_total": "lots"}', "Bad arguments for list_invoices"),
])
def test_a_bad_tool_call_is_answered_with_an_error_not_a_crash(record, name, arguments, error):
    assert json.loads(chat.call(record, name, arguments))["error"].startswith(error)


def test_every_tool_the_llm_is_offered_exists_and_only_reads():
    assert [t["function"]["name"] for t in chat.TOOLS] == list(chat.FUNCTIONS) == [
        "summary", "list_invoices", "get_invoice", "approval_trail"]


def scripted(*turns):
    """A fake LLM: answers with each turn in order; records what it was sent."""
    seen, left = [], list(turns)

    def ask(messages):
        seen.append([dict(m) for m in messages])
        turn = left.pop(0)
        if isinstance(turn, str):
            return {"role": "assistant", "content": turn}
        return {"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{n}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
            for n, (name, args) in enumerate(turn)]}
    return ask, seen


def test_the_graph_runs_the_tools_the_llm_asks_for_and_hands_back_the_results(record):
    ask, seen = scripted([("list_invoices", {"status": "Needs review"}), ("summary", {})], "One invoice needs review: ID 2.")
    graph = build_chat(record, ask)
    state = graph.invoke({"messages": [{"role": "user", "content": "what needs review?"}], "rounds": 0},
                         {"configurable": {"thread_id": "t"}})
    assert state["messages"][-1]["content"] == "One invoice needs review: ID 2."
    tool_results = [m for m in seen[1] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_results] == ["c0", "c1"]
    assert json.loads(tool_results[0]["content"])["invoices"][0]["id"] == 2
    assert {(e.source, e.target) for e in graph.get_graph().edges} == {
        ("__start__", "agent"), ("agent", "tools"), ("tools", "agent"), ("agent", "__end__")}


def test_the_conversation_is_remembered_within_the_session(record):
    ask, seen = scripted("Two.", "The second is ID 2.")
    graph, config = build_chat(record, ask), {"configurable": {"thread_id": "t"}}
    graph.invoke({"messages": [{"role": "user", "content": "how many invoices?"}], "rounds": 0}, config)
    graph.invoke({"messages": [{"role": "user", "content": "and the second one?"}], "rounds": 0}, config)
    assert [m["content"] for m in seen[1]] == ["how many invoices?", "Two.", "and the second one?"]


def test_an_llm_that_never_stops_calling_tools_is_stopped(record):
    ask, seen = scripted(*[[("summary", {})]] * (MAX_ROUNDS + 1))
    state = build_chat(record, ask).invoke({"messages": [{"role": "user", "content": "loop"}], "rounds": 0},
                                           {"configurable": {"thread_id": "t"}})
    assert len(seen) == MAX_ROUNDS + 1 and state["messages"][-1] == {
        "role": "assistant", "content": "I could not finish looking this up."}


def test_the_chat_command_answers_one_question_and_shows_what_it_looked_up(record, tmp_path, capsys):
    ask, _ = scripted([("get_invoice", {"invoice_id": 2})], "ID 2 is flagged: the total does not add up.")
    assert main(["--data", str(tmp_path), "chat", "why is 2 flagged?"], answer=ask) == 0
    assert capsys.readouterr().out == ('  [looked up: get_invoice {"invoice_id": 2}]\n'
                                       "ID 2 is flagged: the total does not add up.\n")


def test_the_chat_command_holds_a_conversation_until_an_empty_line(record, tmp_path, capsys, monkeypatch):
    ask, seen = scripted("Two.", "Yes.")
    lines = iter(["how many?", "sure?", ""])
    monkeypatch.setattr("builtins.input", lambda prompt: next(lines))
    assert main(["--data", str(tmp_path), "chat"], answer=ask) == 0
    assert capsys.readouterr().out == "Two.\nYes.\n" and len(seen[1]) == 3


def test_chat_without_a_record_says_so(tmp_path, capsys):
    assert main(["--data", str(tmp_path), "chat", "hello"], answer=lambda m: 1 / 0) == 1
    assert "There is no record" in capsys.readouterr().out
