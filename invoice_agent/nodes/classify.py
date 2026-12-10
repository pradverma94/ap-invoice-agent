"""The LLM reads the approver's reply. The reply is stored with its answer, so it is never dealt with twice.
If the LLM cannot be asked, nothing is stored and the invoice goes back to waiting: the next pass finds the
same reply and tries again."""
import requests

from ..core import classify, decide, extract, store
from ..graph.state import Context, InvoiceState


def run(ctx: Context, state: InvoiceState) -> dict:
    reply, level = state["reply"], int(state["status"][-1])
    try:
        answer, reason = classify.classify(reply["text"], ctx.classify)
    except (decide.NoKey, requests.RequestException, extract.Unreadable) as e:
        return {"answer": None, "reason": f"The LLM could not be asked: {e}"}
    store.save_reply(ctx.db, reply["gmail_id"], state["invoice_id"], level, reply["sender"], reply["received_at"],
                     classify.newest(reply["text"]), answer, reason)
    return {"answer": answer, "reason": reason}
