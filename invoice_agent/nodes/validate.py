"""Plain code checks what the invoice says (extraction, with a person's corrections on top), matches the
master data, compares it with earlier invoices, and stores its status. A file that could not be read after
every attempt is flagged here too. A flagged invoice goes on to wait for a fix."""
from ..core import store, validate
from ..graph.state import Context, InvoiceState


def run(ctx: Context, state: InvoiceState) -> dict:
    invoice_id = state["invoice_id"]
    if state.get("edits"):  # a person's corrections, handed over by wait_fix
        store.correct(ctx.db, invoice_id, state["edits"])
    result = validate.validate(store.fields(ctx.db, invoice_id), ctx.vendors, ctx.properties,
                               lambda key, vendor_code: store.earlier(ctx.db, invoice_id, key, vendor_code))
    replaced = result.pop("supersedes")
    store.set_status(ctx.db, invoice_id, **result)
    if replaced is not None:
        store.supersede(ctx.db, replaced, by=invoice_id)
    return {"status": result["status"], "flag_reason": result["flag_reason"], "edits": None}


def route(state: InvoiceState) -> str:
    return {validate.NEEDS_REVIEW: "wait_fix", validate.NEW: "send"}.get(state["status"], "__end__")
