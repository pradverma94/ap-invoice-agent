"""Writes the email and its invoices to the record in one transaction. After this the email is seen."""
from ..core import store
from ..graph.state import Context, State


def run(ctx: Context, state: State) -> dict:
    mail, decision, invoices = state["email"], state["decision"], state.get("invoices", [])
    store.record(ctx.db, mail, decision, invoices)
    return {"emails": [{"subject": mail.subject, "sender": mail.sender, "is_invoice": decision.is_invoice,
                        "probability": decision.probability, "invoices": invoices}]}
