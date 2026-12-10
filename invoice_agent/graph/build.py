"""The intake graph: one pass over the mailbox. Every route is chosen by plain code from the state.

    START -> gmail --(one branch per new email)--> email -> END
                └──(nothing new)──────────────────────────────┘

    email, the branch for one email:
    START -> fetch -> is_invoice --(invoice)--> split -> record -> END
                           └──(not invoice)────────────────┘

The branches run one after another. The graph has no pauses and an email is written to the record only in the
last node of its branch, so it needs no checkpointer: an email whose branch was cut short is simply not
recorded, and the next pass starts it again.

The invoice graph: what happens to one attachment of an invoice email. One saved thread per attachment:

    START -> extract --(read, or given up)--> validate --(New)--> send -> wait_reply ⏸ -> classify -> decide
                 │                             │    ▲  └──(Not an invoice)──> END
                 │                (Needs review)    │ (a person's corrections)
                 │                             ▼    │
                 │                            wait_fix ⏸
                 └──(failed, attempts left: the next pass tries again)──> END

A flagged invoice pauses in wait_fix. It is resumed with the corrections read from the register, and is
checked again; still flagged, it pauses again. A clean invoice is sent to its first approver and pauses in
wait_reply. It is resumed with the approver's reply; the LLM reads it (classify) and plain code decides:

    decide --(approved, more levels)--> send (the next approver) -> wait_reply ⏸
       ├──(approved at the last level, or rejected)--> END
       └──(a question, or no clear answer)--> wait_reply ⏸
"""
from __future__ import annotations

from functools import partial

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from ..nodes import (classify, decide, extract, fetch, gmail, is_invoice, record, send, split, validate, wait_fix,
                     wait_reply)
from ..core import chat
from .state import ChatState, Context, IntakeState, InvoiceState, State


def build_intake(ctx: Context):
    g = StateGraph(IntakeState)
    g.add_node("gmail", partial(gmail.run, ctx))
    g.add_node("email", build_email(ctx))
    g.add_edge(START, "gmail")
    g.add_conditional_edges("gmail", lambda state: [Send("email", {"gmail_id": i}) for i in state["new"]] or END,
                            ["email", END])
    g.add_edge("email", END)
    return g.compile(name="intake")


def build_email(ctx: Context):
    g = StateGraph(State)
    for name, node in (("fetch", fetch.run), ("is_invoice", is_invoice.run),
                       ("split", split.run), ("record", record.run)):
        g.add_node(name, partial(node, ctx))
    g.add_edge(START, "fetch")
    g.add_edge("fetch", "is_invoice")
    g.add_conditional_edges("is_invoice", is_invoice.route, ["split", "record"])
    g.add_edge("split", "record")
    g.add_edge("record", END)
    return g.compile(name="email")


def build_invoice(ctx: Context):
    g = StateGraph(InvoiceState)
    g.add_node("extract", partial(extract.run, ctx))
    g.add_node("validate", partial(validate.run, ctx))
    g.add_edge(START, "extract")
    g.add_conditional_edges("extract", extract.route, ["validate", END])
    g.add_node("wait_fix", partial(wait_fix.run, ctx))
    g.add_node("send", partial(send.run, ctx))
    g.add_node("wait_reply", partial(wait_reply.run, ctx))
    g.add_conditional_edges("validate", validate.route, ["wait_fix", "send", END])
    g.add_conditional_edges("send", send.route, ["wait_reply", END])
    g.add_node("classify", partial(classify.run, ctx))
    g.add_node("decide", partial(decide.run, ctx))
    g.add_edge("wait_reply", "classify")
    g.add_edge("classify", "decide")
    g.add_conditional_edges("decide", decide.route, ["send", "wait_reply", END])
    g.add_edge("wait_fix", "validate")
    return g.compile(name="invoice", checkpointer=ctx.checkpointer or InMemorySaver())


def thread(invoice_id: int) -> dict:
    """The config that names one attachment's saved thread."""
    return {"configurable": {"thread_id": f"invoice-{invoice_id}"}}


SYNC = "sync"  # durability of the invoice graph: each step is saved before the next one starts, so a reply or a
               # correction taken by one step is in graph.db before a later step records it in agent.db


MAX_ROUNDS = 6  # tool rounds for one question before the assistant must answer


def build_chat(db, ask=chat.ask_openrouter):
    """The chat graph: the LLM answers a question about the invoices, calling read-only tools as it needs.

        START -> agent --(wants tools)--> tools -> agent ... --(has its answer)--> END

    `db`: the record, opened read-only. The conversation is kept in memory under its thread id, for as long
    as the program runs; nothing is written to disk."""
    def agent(state: ChatState) -> dict:
        message = ask(state["messages"])
        if message.get("tool_calls") and state.get("rounds", 0) >= MAX_ROUNDS:  # enough looking up: it must stop
            message = {"role": "assistant", "content": message["content"] or "I could not finish looking this up."}
        return {"messages": [message]}

    def tools(state: ChatState) -> dict:
        return {"rounds": state.get("rounds", 0) + 1,
                "messages": [{"role": "tool", "tool_call_id": c["id"],
                              "content": chat.call(db, c["function"]["name"], c["function"]["arguments"])}
                             for c in state["messages"][-1]["tool_calls"]]}

    def route(state: ChatState) -> str:
        return "tools" if state["messages"][-1].get("tool_calls") else END

    g = StateGraph(ChatState)
    g.add_node("agent", agent)
    g.add_node("tools", tools)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route, ["tools", END])
    g.add_edge("tools", "agent")
    return g.compile(name="chat", checkpointer=InMemorySaver())
