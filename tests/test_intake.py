"""Step 6: the intake graph (a pass starts at Gmail), polling and the run lock. Fake Gmail, fake APIs."""
import fcntl

from invoice_agent.__main__ import LOCK, main
from invoice_agent.core import gmail, store
from invoice_agent.graph.build import build_intake
from invoice_agent.graph.state import Context
from tests.test_gmail import FakeService, raw

PDF = b"%PDF-1.4 invoice"


def ask(state, questions):
    return {"is_invoice": {"noul": 0.96 if "Invoice" in state else 0.02}}


def intake(tmp_path, mails):
    ctx = Context(gmail.Gmail(FakeService(mails)), store.connect(tmp_path), tmp_path, ask)
    return ctx, build_intake(ctx)


def test_a_pass_starts_at_gmail_and_each_email_goes_through_its_own_branch(tmp_path):
    edges = {(e.source, e.target) for e in intake(tmp_path, {})[1].get_graph(xray=True).edges}
    assert edges == {
        ("__start__", "gmail"), ("gmail", "email:fetch"), ("gmail", "__end__"),
        ("email:fetch", "email:is_invoice"), ("email:is_invoice", "email:split"),
        ("email:is_invoice", "email:record"), ("email:split", "email:record"), ("email:record", "__end__")}


def test_a_pass_records_every_new_email_oldest_first(tmp_path):
    ctx, graph = intake(tmp_path, {"m3": raw("Invoice C", attach=[("c.pdf", "application", "pdf", PDF)]),
                                   "m2": raw("Newsletter"), "m1": raw("Invoice A")})
    state = graph.invoke({"query": "q", "limit": 10}, {"max_concurrency": 1})
    assert state["new"] == ["m1", "m2", "m3"] and state["waiting"] == 0
    assert [(e["subject"], e["is_invoice"], len(e["invoices"])) for e in state["emails"]] == [
        ("Invoice A", True, 0), ("Newsletter", False, 0), ("Invoice C", True, 1)]
    assert all(store.seen(ctx.db, i) for i in ("m1", "m2", "m3"))


def test_the_limit_leaves_the_newest_waiting_and_a_pass_with_nothing_new_ends_at_gmail(tmp_path):
    ctx, graph = intake(tmp_path, {"m3": raw("Invoice C"), "m2": raw("Invoice B"), "m1": raw("Invoice A")})
    state = graph.invoke({"query": "q", "limit": 2}, {"max_concurrency": 1})
    assert state["new"] == ["m1", "m2"] and state["waiting"] == 1
    assert graph.invoke({"query": "q", "limit": 2}, {"max_concurrency": 1})["new"] == ["m3"]
    assert graph.invoke({"query": "q", "limit": 2}, {"max_concurrency": 1}) == {
        "query": "q", "limit": 2, "new": [], "waiting": 0, "emails": []}


class Sleeper:
    """A fake sleep: runs `between` after the first pass and stops the poller after `passes` passes."""
    def __init__(self, passes, between=lambda: None):
        self.passes, self.between, self.calls = passes, between, []

    def __call__(self, seconds):
        self.calls.append(seconds)
        if len(self.calls) == 1:
            self.between()
        if len(self.calls) == self.passes:
            raise KeyboardInterrupt


def poll(tmp_path, service, sleep, ask=ask):
    return main(["--data", str(tmp_path), "run", "--every", "30"], connect=lambda secrets: gmail.Gmail(service),
                ask=ask, read=lambda document: {"document_type": "invoice"}, sleep=sleep)


def test_the_poller_picks_up_an_email_that_arrives_between_passes(tmp_path, capsys):
    service = FakeService({"m1": raw("Invoice A")})
    sleep = Sleeper(3, between=lambda: service.mails.update({"m2": raw("Invoice B", attach=[
        ("b.pdf", "application", "pdf", PDF)])}))
    assert poll(tmp_path, service, sleep) == 0
    out = capsys.readouterr().out
    assert "Checking the mailbox every 30 seconds" in out and out.rstrip().endswith("Stopped")
    assert out.index("Invoice A") < out.index("Invoice B") and "b.pdf  invoice" in out
    assert sleep.calls == [30, 30, 30]
    assert out.count("new emails") == 2  # the third pass found nothing and printed nothing


def test_the_poller_outlives_a_failed_pass(tmp_path, capsys):
    service = FakeService({"m1": raw("Invoice A")})
    broken = service.list
    service.list = lambda **kw: (_ for _ in ()).throw(OSError("Gmail is unreachable"))
    sleep = Sleeper(2, between=lambda: setattr(service, "list", broken))
    assert poll(tmp_path, service, sleep) == 0
    out = capsys.readouterr().out
    assert "this pass failed: Gmail is unreachable" in out and "1 new emails: 1 invoice" in out


def test_a_second_run_on_the_same_data_folder_is_refused(tmp_path, capsys):
    service = FakeService({"m1": raw("Invoice A")})
    with open(tmp_path / LOCK, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert main(["--data", str(tmp_path), "run"], connect=lambda secrets: gmail.Gmail(service), ask=ask) == 1
    assert "Another run is already working on" in capsys.readouterr().out
    assert not store.seen(store.connect(tmp_path), "m1")
    assert main(["--data", str(tmp_path), "run"], connect=lambda secrets: gmail.Gmail(service), ask=ask,
                read=lambda document: {}) == 0  # the lock is free again
