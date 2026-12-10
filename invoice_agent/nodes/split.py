"""One record per attachment of an invoice email, whatever its type: none is skipped, extraction reads them
all. The originals are saved here, before anything is recorded."""
from ..core import attachments
from ..graph.state import Context, State


def run(ctx: Context, state: State) -> dict:
    invoices = []
    for a in state["email"].attachments:
        sha256, document = attachments.save(ctx.data_dir, a)
        invoices.append({"filename": a.filename, "content_type": a.content_type,
                         "sha256": sha256, "document": document})
    return {"invoices": invoices}
