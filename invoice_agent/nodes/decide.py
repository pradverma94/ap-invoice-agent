"""Plain code turns the approver's answer into what happens next:

    approve, more levels to go   the next approver is asked
    approve, last level          Approved
    reject                       Rejected, with the reason; the AP team is told
    question, unclear            still pending; the AP team is told what the approver wrote
    no answer from the LLM       still pending; the next pass tries again
"""
from decimal import Decimal

from ..core import approval, outbox, store
from ..graph.state import Context, InvoiceState


def run(ctx: Context, state: InvoiceState) -> dict:
    invoice_id, answer, level = state["invoice_id"], state["answer"], int(state["status"][-1])
    fields, status = store.fields(ctx.db, invoice_id), store.status(ctx.db, invoice_id)
    approvers, _ = approval.plan_for(Decimal(fields["total_amount"]), ctx.properties, status["property_code"])

    def tell_ap(kind: str, reference: str) -> None:
        if ctx.ap_address:
            subject, text = approval.notice(kind, invoice_id, level, approvers[level - 1], state["reason"], fields, status)
            outbox.deliver(ctx.db, ctx.mailbox, ctx.dry_run, reference, invoice_id, ctx.ap_address, subject, text)

    if answer == "approve" and level < len(approvers):
        return {"level": level + 1}
    if answer == "approve":
        store.move(ctx.db, invoice_id, "Approved")
        return {"status": "Approved"}
    if answer == "reject":
        reason = f"Rejected by {approvers[level - 1]} (L{level}): {state['reason'] or 'no reason given'}"
        tell_ap("rejected", f"AP-{invoice_id}-REJECTED")  # before the status: a failed send is retried
        store.move(ctx.db, invoice_id, "Rejected", reason)
        return {"status": "Rejected", "flag_reason": reason}
    if answer in ("question", "unclear"):
        tell_ap("question", f"AP-{invoice_id}-L{level}-NOTE-{state['reply']['gmail_id']}")
    return {}


def route(state: InvoiceState) -> str:
    if state["status"] in ("Approved", "Rejected"):
        return "__end__"
    return "send" if state["answer"] == "approve" else "wait_reply"
