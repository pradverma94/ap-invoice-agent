"""The LLM reads one attachment and the result is stored straight away, so a later failure in the run never
pays for this call again. A file already read is not read again; a file that cannot be read is counted as a
failed attempt, and after store.MAX_ATTEMPTS of them it is given up (`exhausted`) and goes on to be flagged."""
import requests

from ..core import extract, store
from ..graph.state import Context, InvoiceState


REFUSED = (400, 413, 415, 422)  # the LLM service says this request, so this file, cannot be handled


def run(ctx: Context, state: InvoiceState) -> dict:
    row = store.invoice(ctx.db, state["invoice_id"])
    fields, attempts, error = store.extraction(ctx.db, row["id"])
    if fields is not None:
        return {"fields": fields}
    if attempts < store.MAX_ATTEMPTS:
        try:
            fields = extract.extract((ctx.data_dir / row["document"]).read_bytes(), row["content_type"],
                                     row["filename"], ctx.read)
        except (extract.Unreadable, requests.HTTPError) as e:
            if isinstance(e, requests.HTTPError) and getattr(e.response, "status_code", None) not in REFUSED:
                raise  # an outage or a problem with the account: it says nothing about this file
            store.count_failure(ctx.db, row["id"], str(e))
            attempts, error = attempts + 1, str(e)
        else:
            store.save_fields(ctx.db, row["id"], fields)
            return {"fields": fields}
    return {"error": error, "exhausted": attempts >= store.MAX_ATTEMPTS}


def route(state: InvoiceState) -> str:
    """On to the checks once the file is read or given up; otherwise stop, and the next pass tries again."""
    return "validate" if "fields" in state or state.get("exhausted") else "__end__"
