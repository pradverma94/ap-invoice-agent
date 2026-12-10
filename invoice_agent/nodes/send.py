"""An invoice is sent to the approver of its current level (the first one, unless an approval moved it on),
with the original attached, and becomes Pending L<level>. The send goes through the outbox, so a repeated run
never sends it twice. In a dry run the email is printed and the status is left as it is."""
from decimal import Decimal

from ..core import approval, outbox, store
from ..core.gmail import Attachment
from ..graph.state import Context, InvoiceState


def email(ctx: Context, invoice_id: int, level: int) -> tuple[str, str, str, list[Attachment]]:
    """(approver, subject, text, [the original]) of the request for one level. Reminders send it again."""
    row, fields, status = (store.invoice(ctx.db, invoice_id), store.fields(ctx.db, invoice_id),
                           store.status(ctx.db, invoice_id))
    approvers, _ = approval.plan_for(Decimal(fields["total_amount"]), ctx.properties, status["property_code"])
    approval.approver(Decimal(fields["total_amount"]), ctx.properties, status["property_code"], level)
    approved = [(n, approvers[n - 1], when) for n, when in store.approvals(ctx.db, invoice_id) if n < level]
    subject, text = approval.request(invoice_id, level, len(approvers), fields, status, approved)
    original = Attachment(row["filename"], row["content_type"], (ctx.data_dir / row["document"]).read_bytes())
    return approvers[level - 1], subject, text, [original]


def run(ctx: Context, state: InvoiceState) -> dict:
    invoice_id, level = state["invoice_id"], state.get("level", 1)
    if not outbox.deliver(ctx.db, ctx.mailbox, ctx.dry_run, f"AP-{invoice_id}-L{level}", invoice_id,
                          *email(ctx, invoice_id, level)):
        return {}
    store.move(ctx.db, invoice_id, f"Pending L{level}")
    return {"status": f"Pending L{level}", "level": level}


def route(state: InvoiceState) -> str:
    return "wait_reply" if state["status"].startswith("Pending") else "__end__"
