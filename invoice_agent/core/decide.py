"""Step 2: is this email an invoice email? One yes/no question to OpenRouter's Decisions API.

The API does not write text: it returns the probability that the answer is yes, and plain code compares it
with THRESHOLD. There are only two outcomes, so anything doubtful (no usable answer) counts as an invoice
and goes on to extraction, where the later checks can flag it.
`decide` is given the function that asks the API, so tests hand it a fake one and never touch the network.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from .gmail import Email

URL = "https://openrouter.ai/api/alpha/decisions"
MODEL = "openai/gpt-6-luna-decisions"
THRESHOLD = 0.5      # yes-probability at or above this is an invoice email
BODY_LIMIT = 4000    # characters of the body that are sent

QUESTION = {
    "type": "noul",
    "instructions": "Is a vendor sending a bill for accounts payable to process with this email?",
    "criteria": {
        "true": "The email delivers an invoice, credit note or payment reminder, attached or in the body",
        "false": "Anything else: newsletters, marketing, quotations, order confirmations, statements, "
                 "replies in an approval conversation, personal or automatic mail",
    },
}


class NoKey(Exception):
    """OPENROUTER_API_KEY is not set."""


@dataclass
class Decision:
    is_invoice: bool
    probability: float | None  # the API's yes-probability; None when it gave no usable answer


def state(email: Email) -> str:
    """What the API reads: sender, subject, attachment names and types, and the start of the body. The
    attachments themselves are not sent."""
    files = [f"{a.filename or '(no name)'} ({a.content_type})" for a in email.attachments]
    return (f"From: {email.sender}\nSubject: {email.subject}\n"
            f"Attachments: {', '.join(files) or 'none'}\n\n{email.text[:BODY_LIMIT]}")


def ask_openrouter(state: str, questions: dict) -> dict:
    """The answers, by question name. Raises NoKey without a key, and requests' errors on a failed call."""
    import requests
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise NoKey("OPENROUTER_API_KEY is not set: add it to your settings file or the environment")
    response = requests.post(URL, headers={"Authorization": f"Bearer {key}"}, timeout=30,
                             json={"model": MODEL, "state": state, "questions": questions})
    response.raise_for_status()
    return response.json()["answers"]


def decide(email: Email, ask=ask_openrouter) -> Decision:
    probability = ask(state(email), {"is_invoice": QUESTION}).get("is_invoice", {}).get("noul")
    if isinstance(probability, bool) or not isinstance(probability, (int, float)):
        return Decision(True, None)
    return Decision(probability >= THRESHOLD, probability)
