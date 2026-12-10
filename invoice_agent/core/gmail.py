"""Step 1: the real mailbox. Sign in to Gmail once, then read messages as plain Email objects.

Sign-in is Google's OAuth flow for a desktop app: `credentials.json` (the OAuth client you create in Google
Cloud) and `token.json` (written after you sign in) both live in the secrets folder, which is never committed.
Everything after sign-in goes through `Gmail`, which is given the Google service object, so tests hand it a
fake one and never touch the network.
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses, parseaddr
from pathlib import Path

# Read and label mail, and send it (approval requests and alerts).
SCOPES = ["https://www.googleapis.com/auth/gmail.modify", "https://www.googleapis.com/auth/gmail.send"]
CREDENTIALS, TOKEN = "credentials.json", "token.json"


class NotSignedIn(Exception):
    """There is no usable sign-in. The message says what to do."""


@dataclass
class Attachment:
    filename: str
    content_type: str
    data: bytes
    inline: bool = False     # shown inside the body (logos, signatures) rather than attached as a file


@dataclass
class Email:
    gmail_id: str            # Gmail's id for the message: the identity used for "never twice"
    thread_id: str           # Gmail's id for the conversation
    message_id: str          # the Message-ID header, used for In-Reply-To when answering
    sender: str              # address only, lower case
    to: list[str]
    subject: str
    received_at: str         # ISO 8601, UTC: when Gmail received it, not the Date the sender wrote
    text: str                # the plain-text body
    references: list[str] = field(default_factory=list)  # Message-IDs this one answers
    attachments: list[Attachment] = field(default_factory=list)


def sign_in(secrets: str | Path) -> None:
    """Open the browser for Google's consent page and save the token. Run once, by a person."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    secrets = Path(secrets)
    if not (secrets / CREDENTIALS).is_file():
        raise NotSignedIn(f"Put the OAuth client file from Google Cloud at {secrets / CREDENTIALS} first")
    flow = InstalledAppFlow.from_client_secrets_file(str(secrets / CREDENTIALS), SCOPES)
    credentials = flow.run_local_server(port=0)
    (secrets / TOKEN).write_text(credentials.to_json())
    (secrets / TOKEN).chmod(0o600)


def connect(secrets: str | Path) -> "Gmail":
    """A Gmail for the signed-in account. Refreshes an expired token; never opens a browser."""
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    token = Path(secrets) / TOKEN
    hint = "run: python -m invoice_agent gmail-auth"
    if not token.is_file():
        raise NotSignedIn(f"Not signed in to Gmail yet: {hint}")
    credentials = Credentials.from_authorized_user_file(str(token), SCOPES)
    if not credentials.valid:
        try:
            credentials.refresh(Request())
        except RefreshError as e:
            raise NotSignedIn(f"The Gmail sign-in has expired or was withdrawn ({e}): {hint}") from e
        token.write_text(credentials.to_json())
    return Gmail(build("gmail", "v1", credentials=credentials, cache_discovery=False))


class Gmail:
    def __init__(self, service):
        self._messages = service.users().messages()
        self._profile = service.users().getProfile(userId="me")

    def address(self) -> str:
        """The mailbox this sign-in belongs to."""
        return self._profile.execute()["emailAddress"]

    def search(self, query: str, limit: int = 50) -> list[str]:
        """Gmail ids of the messages matching a Gmail search (the same syntax as the search box), newest
        first, at most `limit`."""
        ids, page = [], None
        while len(ids) < limit:
            found = self._messages.list(userId="me", q=query, pageToken=page,
                                        maxResults=min(100, limit - len(ids))).execute()
            ids += [m["id"] for m in found.get("messages", [])]
            page = found.get("nextPageToken")
            if not page:
                break
        return ids[:limit]

    def send(self, to: str, subject: str, text: str, attachments: list[Attachment] = (),
             thread_id: str | None = None, in_reply_to: str | None = None) -> tuple[str, str]:
        """Send a plain-text email from the mailbox. Returns Gmail's (message id, thread id) for it.
        To put it in an existing conversation, give that thread's id and the Message-ID of the email it
        follows; the subject must be that email's subject (a leading "Re: " is fine)."""
        m = EmailMessage()
        m["To"], m["Subject"] = to, " ".join(subject.split())  # a header is one line
        if in_reply_to:
            m["In-Reply-To"] = m["References"] = in_reply_to
        m.set_content(text)
        for a in attachments:
            maintype, _, subtype = a.content_type.partition("/")
            m.add_attachment(a.data, maintype=maintype if subtype else "application",
                             subtype=subtype or "octet-stream", filename=a.filename)
        body = {"raw": base64.urlsafe_b64encode(m.as_bytes()).decode()} | ({"threadId": thread_id} if thread_id else {})
        sent = self._messages.send(userId="me", body=body).execute()
        return sent["id"], sent["threadId"]

    def fetch(self, gmail_id: str) -> Email:
        raw = self._messages.get(userId="me", id=gmail_id, format="raw").execute()
        return parse(base64.urlsafe_b64decode(raw["raw"]), raw["id"], raw["threadId"], int(raw["internalDate"]))


def _text(body) -> str:
    try:
        return body.get_content()
    except LookupError:  # a character set Python does not know: read what can be read
        return (body.get_payload(decode=True) or b"").decode("utf-8", "replace")


def parse(raw: bytes, gmail_id: str, thread_id: str, internal_ms: int) -> Email:
    """One raw RFC 5322 message as an Email. `internal_ms` is Gmail's internalDate. Every part with a file
    name or a disposition is an attachment; which of them are invoices is decided later."""
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    body = msg.get_body(preferencelist=("plain",))
    attachments = [
        Attachment(part.get_filename() or "", part.get_content_type(), part.get_payload(decode=True) or b"",
                   inline=part.get_content_disposition() == "inline")
        for part in msg.walk()
        if not part.is_multipart() and part is not body
        and (part.get_filename() or part.get_content_disposition())]
    return Email(
        gmail_id=gmail_id, thread_id=thread_id,
        message_id=str(msg.get("Message-ID") or "").strip(),
        sender=parseaddr(str(msg.get("From", "")))[1].lower(),
        to=[address.lower() for _, address in getaddresses(msg.get_all("To", [])) if address],
        subject=str(msg.get("Subject", "")).strip(),
        received_at=datetime.fromtimestamp(internal_ms / 1000, timezone.utc).isoformat(),
        text=_text(body).strip() if body is not None else "",
        references=re.findall(r"<[^<>\s]+>", f"{msg.get('In-Reply-To', '')} {msg.get('References', '')}"),
        attachments=attachments)
