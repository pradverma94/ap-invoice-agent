"""Asks Gmail what is new: the emails matching the search that are not in the record yet, oldest first, at
most `limit` of them. This is where a pass starts."""
from ..core import store
from ..graph.state import Context, IntakeState

SEARCH_MAX = 500  # how far back one pass looks for emails it has not seen


def run(ctx: Context, state: IntakeState) -> dict:
    new = [i for i in reversed(ctx.mailbox.search(state["query"], SEARCH_MAX)) if not store.seen(ctx.db, i)]
    return {"new": new[:state["limit"]], "waiting": max(0, len(new) - state["limit"])}
