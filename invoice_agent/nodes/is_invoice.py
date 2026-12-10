"""The Decisions API says whether this is an invoice email. Plain code applies the threshold.

An email that carries one of the agent's own references in its subject ([AP-3-L1]) is an approval request,
an alert, or a reply to one. It is never an invoice email, whatever it has attached, so the API is not asked."""
import re

from ..core import decide
from ..graph.state import Context, State

# Only the shapes the agent writes: a vendor's own "[AP-2026-0412]" is not one of them.
OWN = re.compile(r"\[AP-\d+-(L[123](-NOTE-\w+)?|REVIEW|REJECTED|TIMEOUT|LATE-\w+)\]")


def run(ctx: Context, state: State) -> dict:
    if OWN.search(state["email"].subject):
        return {"decision": decide.Decision(False, None)}
    return {"decision": decide.decide(state["email"], ctx.ask)}


def route(state: State) -> str:
    return "split" if state["decision"].is_invoice else "record"
