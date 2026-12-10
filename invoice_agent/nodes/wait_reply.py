"""An invoice whose approval request is sent pauses here until its approver answers. The run that finds the
reply resumes it with {gmail_id, sender, received_at, text}."""
from langgraph.types import interrupt

from ..graph.state import Context, InvoiceState


def run(ctx: Context, state: InvoiceState) -> dict:
    return {"reply": interrupt({"invoice_id": state["invoice_id"], "waiting_for": state["status"]})}
