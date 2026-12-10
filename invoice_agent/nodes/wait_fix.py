"""A flagged invoice pauses here until a person corrects it. The run that resumes it hands over the
corrections ({field: value}, read from the register); validate stores them and checks the invoice again.
Nothing is written here: the corrections reach agent.db only after this step is saved in graph.db."""
from langgraph.types import interrupt

from ..graph.state import Context, InvoiceState


def run(ctx: Context, state: InvoiceState) -> dict:
    edits = interrupt({"invoice_id": state["invoice_id"], "flag_reason": state.get("flag_reason")})
    return {"edits": edits, "corrected": sorted(edits)}
