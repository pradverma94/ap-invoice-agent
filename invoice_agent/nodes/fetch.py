"""Reads one email from Gmail."""
from ..graph.state import Context, State


def run(ctx: Context, state: State) -> dict:
    return {"email": ctx.mailbox.fetch(state["gmail_id"])}
