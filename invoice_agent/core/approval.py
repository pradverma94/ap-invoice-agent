"""Who has to approve an invoice. Plain code."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal


REMIND_AFTER, MAX_REMINDERS, TIMEOUT_AFTER = timedelta(days=2), 2, timedelta(days=5)  # calendar days


def due(sent: datetime, reminders: int, now: datetime) -> str | None:
    """What an unanswered request needs now. `sent`: when this level's request went out; `reminders`: how
    many reminders it has had. A reminder every 2 days, two at most, one per pass; then, 5 days after the
    request, time-out. The clock does not stop for a question, and starts again with each new level."""
    waited = now - sent
    if reminders < MAX_REMINDERS:
        return "remind" if waited >= REMIND_AFTER * (reminders + 1) else None
    return "timeout" if waited >= TIMEOUT_AFTER else None


def reminder(number: int, reference: str, sent: datetime, text: str) -> str:
    """The text of a reminder: the request again, saying which reminder it is. It is sent in the request's
    thread, so it has no subject of its own; its reference is in the first line."""
    return (f"Reminder {number} of {MAX_REMINDERS} ({reference}): this invoice has been waiting for your decision "
            f"since {sent:%Y-%m-%d}.\n\n{text}")


def levels(total: Decimal) -> int:
    """Up to 1,000: L1. Up to 10,000: L1 then L2. Above: L1, L2, L3. "Up to" includes the limit."""
    return 1 if total <= 1000 else 2 if total <= 10000 else 3


def reachable(properties: list[dict], mailbox: str) -> list[dict]:
    """The property master with every approver address that can never receive mail (the reserved .test
    domain of the sample data) turned into a plus-address of the agent's own mailbox:
    manager.p001@example-realty.test becomes name+manager.p001@gmail.com. Real addresses are left alone.
    Approval mail to sample approvers then arrives in the mailbox the agent reads, and nowhere else."""
    name, _, domain = mailbox.partition("@")

    def address(value: str | None) -> str | None:
        local, _, host = (value or "").strip().partition("@")
        return f"{name}+{local}@{domain}" if host.lower().endswith(".test") else value

    return [{**p, **{k: address(p.get(k)) for k in ("l1_approver", "l2_approver", "l3_approver")}}
            for p in properties]


def plan_for(total: Decimal, properties: list[dict], property_code: str) -> tuple[list[str], list[str]]:
    """(the approver of each level this total needs, problems) for a property. A level without an approver
    is a problem; so is a code the master lists more than once with different approvers."""
    plans = []
    for p in properties:
        if p["property_code"] == property_code:
            approvers = [(p.get(f"l{n}_approver") or "").strip().lower() for n in range(1, levels(total) + 1)]
            plans.append((approvers, [f"Property {property_code} has no L{n} approver in the property master"
                                      for n, address in enumerate(approvers, start=1) if not address]))
    if not plans:
        return [], [f"Property {property_code} is not in the property master"]
    if any(p != plans[0] for p in plans):
        return plans[0][0], [f"Property {property_code} is listed {len(plans)} times in the property master "
                             "with different approvers: no single match"]
    return plans[0]


class NoApprover(Exception):
    """The property master names nobody for a level an invoice is waiting at."""


def approver(total: Decimal, properties: list[dict], property_code: str, level: int) -> str:
    """Who approves this level. The master can change while an invoice waits, so this can fail."""
    approvers, _ = plan_for(total, properties, property_code)
    if len(approvers) < level or not approvers[level - 1]:
        raise NoApprover(f"Property {property_code} has no L{level} approver in the property master")
    return approvers[level - 1]


def _summary(invoice_id: int, fields: dict | None, vendor_code: str | None, property_code: str | None,
             due_date: str | None) -> str:
    f = fields or {}
    amount = lambda k: f"{f.get('currency') or ''} {Decimal(f[k]):,.2f}".strip() if f.get(k) else "-"
    rows = [("Vendor", f"{f.get('vendor_name') or '-'} ({vendor_code or 'no vendor code'})"),
            ("Invoice number", f.get("invoice_number") or "-"), ("Invoice date", f.get("invoice_date") or "-"),
            ("Due date", due_date or "-"),
            ("Property", f"{f.get('property_name') or f.get('delivery_address') or '-'} ({property_code or 'no property code'})"),
            ("Net", amount("net_amount")), ("Tax", amount("tax_amount")), ("Total", amount("total_amount")),
            ("Register row", f"ID {invoice_id}")]
    return "\n".join(f"{label + ':':16}{value}" for label, value in rows)


def request(invoice_id: int, level: int, of: int, fields: dict, status,
            approved: list[tuple[int, str, str]] = ()) -> tuple[str, str]:
    """(subject, text) of the email asking one approver to approve an invoice. `approved`: the levels before
    this one, each (level, approver, when the approval arrived)."""
    before = "".join(f"  L{n}  {who}  {datetime.fromisoformat(when):%Y-%m-%d %H:%M UTC}\n" for n, who, when in approved)
    total = f"{fields['currency']} {Decimal(fields['total_amount']):,.2f}"
    return (f"Approval needed (L{level} of {of}): invoice {fields['invoice_number']}, {fields['vendor_name']}, {total}",
            f"Please approve or reject this invoice. The original is attached.\n\n"
            f"{_summary(invoice_id, fields, status['vendor_code'], status['property_code'], status['due_date'])}\n\n"
            f"Approval level:  L{level} of {of}\n\n" + (f"Already approved:\n{before}\n" if before else "") +
            "Reply to this email with APPROVE, or with REJECT and the reason.\n")


def base(address: str) -> str:
    """An address without its +tag, lower case: who it belongs to."""
    local, _, domain = address.strip().lower().partition("@")
    return f"{local.split('+')[0]}@{domain}"


def notice(kind: str, invoice_id: int, level: int, approver: str, said: str | None, fields: dict, status) -> tuple[str, str]:
    """(subject, text) telling the AP team an approver rejected an invoice ("rejected"), answered with
    something that is not a decision ("question"), never answered ("timeout": `said` is the flag reason) or
    answered after the time-out ("late")."""
    name = f"{fields['vendor_name']} {fields['invoice_number']}"
    summary = _summary(invoice_id, fields, status["vendor_code"], status["property_code"], status["due_date"])
    if kind == "timeout":
        return (f"Invoice timed out: {name}",
                f"{said}.\nThe invoice was not approved and is closed as Timed out.\n\n{summary}\n")
    if kind == "late":
        return (f"Reply after time-out: {name}",
                f"{approver} (L{level}) replied after this invoice had timed out:\n\n  {said or '(empty)'}\n\n"
                f"The invoice stays Timed out; nothing was approved.\n\n{summary}\n")
    if kind == "rejected":
        return (f"Invoice rejected: {name}",
                f"{approver} (L{level}) rejected this invoice.\nReason: {said or 'none given'}\n\n{summary}\n")
    return (f"Approver has a question: {name}",
            f"{approver} (L{level}) replied to the approval request without approving or rejecting:\n\n"
            f"  {said or '(no clear answer)'}\n\n{summary}\n\n"
            "The invoice is still waiting for this approver. Answer them, and ask them to reply APPROVE or REJECT.\n")


def alert(invoice_id: int, fields: dict | None, status, filename: str) -> tuple[str, str]:
    """(subject, text) of the email telling the AP team that an invoice needs review."""
    f = fields or {}
    name = " ".join(x for x in (f.get("vendor_name"), f.get("invoice_number")) if x) or filename
    reasons = "\n".join(f"  - {r}" for r in status["flag_reason"].split("; "))
    return (f"Invoice needs review: {name}",
            f"This invoice was not sent for approval:\n{reasons}\n\n"
            f"{_summary(invoice_id, fields, status['vendor_code'], status['property_code'], status['due_date'])}\n\n"
            "Correct the row in invoice_register.xlsx and save it; the invoice is checked again on the next pass.\n")
