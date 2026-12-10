"""python -m invoice_agent COMMAND

    gmail-auth                           sign in to Gmail in the browser (once)
    gmail-check [--query Q] [--limit N]  show what the mailbox holds; changes nothing
    decide [--query Q] [--limit N]       say for each email whether it is an invoice email; changes nothing
    run [--query Q] [--limit N] [--every S] [--dry-run]
                                         one pass: take the emails not seen before through the intake graph,
                                         then read and check each attachment of the invoice emails, send
                                         approval requests and alerts, then update the Excel register.
                                         With --every, keep going: a pass, then S seconds of sleep, until
                                         Ctrl-C. With --dry-run, print the emails and send none.
                                         With --now 2026-12-15T10:00, act as if it were that moment (UTC):
                                         for trying reminders and time-outs without waiting days
    skipped                              list the recorded emails that were decided "not invoice"
    chat [QUESTION]                      ask about the invoices; read-only. Without a question, a conversation:
                                         an empty line ends it
    serve [--port P]                     the read-only web API and dashboard on http://127.0.0.1:P (8000)
"""
import argparse
import fcntl
import sqlite3
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import requests
from googleapiclient.errors import HttpError

from decimal import Decimal

from .core import approval, chat, classify, decide, extract, gmail, match, outbox, register, store
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .graph.build import SYNC, build_chat, build_intake, build_invoice, thread
from .graph.state import Context
from .nodes import send

SECRETS, DATA, MASTERS = "secrets", "data", "masters"
LOCK = "run.lock"
GRAPH = "graph.db"  # the invoice graph's saved threads


def line(is_invoice: bool, probability: float | None, subject: str, sender: str) -> str:
    chance = "no usable answer" if probability is None else f"{probability:.2f}"
    return f"{'invoice    ' if is_invoice else 'not invoice'}  {chance}  {subject or '(no subject)'}  from {sender}"


def main(argv: list[str], connect=gmail.connect, ask=decide.ask_openrouter, read=extract.ask_openrouter,
         sleep=time.sleep, reply=classify.ask_openrouter, answer=chat.ask_openrouter) -> int:
    """`connect`, `ask`, `read` and `sleep` are for tests; a normal run signs in with the token in the secrets
    folder and asks OpenRouter."""
    parser = argparse.ArgumentParser(prog="invoice_agent")
    parser.add_argument("--secrets", default=SECRETS, help="folder with credentials.json and token.json")
    parser.add_argument("--data", default=DATA, help="folder with the agent's record")
    parser.add_argument("--masters", default=MASTERS, help="folder with vendor_master.csv and property_master.csv")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("gmail-auth", help="sign in to Gmail in the browser (once)")
    commands.add_parser("skipped", help='list the recorded emails that were decided "not invoice"')
    commands.add_parser("chat", help="ask about the invoices; read-only").add_argument("question", nargs="?")
    commands.add_parser("serve", help="the read-only web API and dashboard").add_argument("--port", type=int, default=8000)
    for name, text in (("gmail-check", "show what the mailbox holds; changes nothing"),
                       ("decide", "say for each email whether it is an invoice email"),
                       ("run", "take the emails not seen before through the mail graph")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--query", default="newer_than:30d", help="a Gmail search, as in the search box")
        command.add_argument("--limit", type=int, default=10)
        if name == "run":
            command.add_argument("--every", type=int, metavar="S", help="keep going: sleep S seconds between passes")
            command.add_argument("--dry-run", action="store_true", help="print the emails the agent would send; send none")
            command.add_argument("--now", type=datetime.fromisoformat, metavar="WHEN",
                                 help="act as if it were this moment (UTC), e.g. 2026-12-15T10:00")
    args = parser.parse_args(argv)

    if args.command == "skipped":
        rows = store.not_invoices(store.connect(args.data))
        for r in rows:
            print(f"{r['received_at'][:16]}  {line(False, r['probability'], r['subject'], r['sender'])}")
        print(f"{len(rows)} emails recorded as not invoice")
        return 0

    if args.command == "chat":
        return talk(args.data, args.question, answer)
    if args.command == "serve":
        import uvicorn
        from .api import create_app
        try:  # the mailbox address, to show where approval mail really goes; the page works without it
            mailbox_address = connect(args.secrets).address()
        except (gmail.NotSignedIn, HttpError, OSError) as e:
            print(f"Not signed in to Gmail ({e}): approver addresses are shown as the property master has them")
            mailbox_address = None
        uvicorn.run(create_app(args.data, answer, masters_dir=args.masters, mailbox_address=mailbox_address),
                    host="127.0.0.1", port=args.port)
        return 0

    try:
        if args.command == "gmail-auth":
            gmail.sign_in(args.secrets)
            print(f"Signed in. The token is saved in {args.secrets}/{gmail.TOKEN}")
            return 0
        mailbox = connect(args.secrets)
    except gmail.NotSignedIn as e:
        print(e)
        return 1

    address = mailbox.address()
    print(f"Mailbox: {address}")
    if args.command == "run":
        try:
            vendors = match.load(args.masters, match.VENDOR_FILE, match.VENDOR_COLUMNS)
            properties = approval.reachable(
                match.load(args.masters, match.PROPERTY_FILE, match.PROPERTY_COLUMNS), address)
        except match.MasterDataError as e:
            print(e)
            return 1
        db = store.connect(args.data)
        saver = SqliteSaver(sqlite3.connect(Path(args.data) / GRAPH, check_same_thread=False))
        name, _, domain = address.partition("@")
        ctx = Context(mailbox, db, Path(args.data), ask, read, vendors, properties, saver, args.dry_run,
                      f"{name}+ap@{domain}", reply)
        if args.now:
            ctx.now = lambda: args.now if args.now.tzinfo else args.now.replace(tzinfo=timezone.utc)
            print(f"Acting as if it were {ctx.now():%Y-%m-%d %H:%M} UTC")
        with open(Path(args.data) / LOCK, "w") as lock:  # released when the run ends, however it ends
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print(f"Another run is already working on {args.data}: stop it first, or wait for it to finish")
                return 1
            if args.every is None:
                return one_pass(ctx, args.query, args.limit)
            return poll(ctx, args.query, args.limit, args.every, sleep)

    ids = mailbox.search(args.query, args.limit)
    for gmail_id in ids:
        mail = mailbox.fetch(gmail_id)
        if args.command == "decide":
            try:
                d = decide.decide(mail, ask)
            except (decide.NoKey, requests.RequestException) as e:
                print(f"The decision API could not be asked: {e}")
                return 1
            print(line(d.is_invoice, d.probability, mail.subject, mail.sender))
            continue
        print(f"\n{mail.subject or '(no subject)'}\n  from {mail.sender}  received {mail.received_at}")
        for a in mail.attachments:
            print(f"  attachment  {a.filename or '(no name)'}  {a.content_type}  {len(a.data):,} bytes")
    print(f"\n{len(ids)} emails match \"{args.query}\"")
    return 0


def talk(data_dir: str, question: str | None, answer) -> int:
    """Answer one question, or hold a conversation until an empty line. The record is opened read-only."""
    if not (Path(data_dir) / store.FILE).is_file():
        print(f"There is no record in {data_dir} yet: run the agent first")
        return 1
    graph, config = build_chat(chat.open_record(data_dir), answer), {"configurable": {"thread_id": "chat"}}
    while True:
        try:
            asked = question or input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if not asked:
            return 0
        try:
            state = graph.invoke({"messages": [{"role": "user", "content": asked}], "rounds": 0}, config)
        except (decide.NoKey, requests.RequestException, extract.Unreadable) as e:
            print(f"The LLM could not be asked: {e}")
            return 1
        turn = state["messages"][max(i for i, m in enumerate(state["messages"]) if m["role"] == "user"):]
        for call in (c for m in turn for c in m.get("tool_calls", ())):
            print(f"  [looked up: {call['function']['name']} {call['function']['arguments']}]")
        print(state["messages"][-1]["content"] or "(no answer)")
        if question:
            return 0


def poll(ctx: Context, query: str, limit: int, every: int, sleep) -> int:
    """Pass after pass until Ctrl-C. The sleep starts when a pass has finished, so passes never overlap. A pass
    that fails (Gmail or the LLM cannot be reached) is reported and the next one tries again."""
    print(f"Checking the mailbox every {every} seconds; Ctrl-C stops")
    try:
        while True:
            try:
                one_pass(ctx, query, limit, quiet=True)
            except Exception as e:  # a poller must outlive any one bad pass
                print(f"{time.strftime('%H:%M:%S')}  this pass failed: {e}")
            sleep(every)
    except KeyboardInterrupt:
        print("Stopped")
        return 0


def one_pass(ctx: Context, query: str, limit: int, quiet: bool = False) -> int:
    """New emails, then their attachments, then what a person corrected in the register, then the register is
    brought in line with the record."""
    ctx.held = []
    code = run(ctx, query, limit, quiet) or read_attachments(ctx, quiet)
    try:
        apply_fixes(ctx)
        chase(ctx, read_replies(ctx))
        send_alerts(ctx)
        added, changed = register.sync(ctx.db, ctx.data_dir, ctx.properties, datetime.now(timezone.utc))
    except register.RegisterOpen as e:
        print(e)
        return code
    except register.RegisterError as e:
        print(e)
        return 1
    if added or changed or not quiet:
        print(f"Register {ctx.data_dir / register.FILENAME}: {added} rows added, {changed} rows updated")
    return code or int(bool(ctx.held))


@contextmanager
def one_invoice(ctx: Context, invoice_id: int):
    """The work on one invoice. If Gmail refuses it, or the invoice's property has no approver for its level
    any more, that is reported and the invoice is tried again on the next pass; the other invoices carry on."""
    try:
        yield
    except (HttpError, approval.NoApprover) as e:
        ctx.held.append(invoice_id)
        print(f"    invoice {invoice_id}  held until the next pass: {e}")


def replies_query(request, invoice_id: int, level: int) -> str:
    """The Gmail search for answers to one request: its reference, and nothing older than the request
    itself, so mail left over from an earlier record with the same reference is not even looked at."""
    sent = int(datetime.fromisoformat(request["sent_at"]).timestamp()) - 60
    return f'subject:"AP-{invoice_id}-L{level}" after:{sent}'


def not_a_reply(ctx: Context, mail, request, invoice_id: int, level: int) -> bool:
    """True when the email is not in the Gmail conversation of this request (an outbox row), which is where
    Reply puts an answer. A reference in the subject alone proves nothing: an invoice number can contain one,
    and a mailbox can hold old mail with the same reference from another data folder. Such an email is
    recorded as ignored, unless it belongs to the conversation of another of the agent's emails."""
    if mail.thread_id == request["thread_id"]:
        return False
    if not store.in_conversation(ctx.db, mail.thread_id):
        store.save_reply(ctx.db, mail.gmail_id, invoice_id, level, mail.sender, mail.received_at, mail.text, "other")
        print(f"    invoice {invoice_id}  email from {mail.sender} ignored: it is not a reply to the L{level} request")
    return True


def apply_fixes(ctx: Context) -> None:
    """Resume every flagged invoice a person corrected in the register: the corrections are stored and the
    invoice is checked again. No LLM is asked."""
    graph = build_invoice(ctx)
    for invoice_id in store.flagged(ctx.db):  # a pass stopped after corrections were taken: finish checking them
        if graph.get_state(thread(invoice_id)).next == ("validate",):
            state = graph.invoke(None, thread(invoice_id), durability=SYNC)
            print(f"    invoice {invoice_id}  carried on after an interrupted pass  -> {state['status']}")
    for invoice_id, edits in register.edits(ctx.db, ctx.data_dir).items():
        if not graph.get_state(thread(invoice_id)).next:  # flagged before threads were saved: bring it to its pause
            graph.invoke({"invoice_id": invoice_id}, thread(invoice_id), durability=SYNC)
        state = graph.invoke(Command(resume=edits), thread(invoice_id), durability=SYNC)
        print(f"    invoice {invoice_id}  corrected in the register: "
              + ", ".join(f"{k} = {v}" for k, v in edits.items()) + f"  -> {state['status']}")
        if state.get("flag_reason"):
            print(f"        {state['flag_reason']}")


def read_replies(ctx: Context) -> None:
    """For every invoice waiting for an approver, look in Gmail for replies to its request (found by the
    reference in the subject) and resume the invoice with each one from that approver, oldest first.
    An invoice whose last pass was cut short after its reply was read (Gmail failed, the run was stopped) is
    first carried on from where it stopped, so no approval is lost.
    Returns the invoices with a reply that could not be read (the LLM is unreachable): they are not chased."""
    unread = set()
    if ctx.dry_run:
        return unread
    graph = build_invoice(ctx)
    for invoice_id, level in store.pending(ctx.db):
        with one_invoice(ctx, invoice_id):
            unread |= replies_to(ctx, graph, invoice_id)
    return unread


def replies_to(ctx: Context, graph, invoice_id: int) -> set[int]:
    status = store.status(ctx.db, invoice_id)["status"]
    if not graph.get_state(thread(invoice_id)).values and status.startswith("Pending"):
        rebuild(graph, invoice_id, int(status[-1]))
    if graph.get_state(thread(invoice_id)).next not in ((), ("wait_reply",)):
        state = graph.invoke(None, thread(invoice_id), durability=SYNC)
        print(f"    invoice {invoice_id}  carried on after an interrupted pass  -> {state['status']}")
    fields, status = store.fields(ctx.db, invoice_id), store.status(ctx.db, invoice_id)
    if graph.get_state(thread(invoice_id)).next != ("wait_reply",) or not status["status"].startswith("Pending"):
        return set()  # it moved on to its end, or its saved thread is gone: a reply cannot be applied to it
    level = int(status["status"][-1])
    approver = approval.approver(Decimal(fields["total_amount"]), ctx.properties, status["property_code"], level)
    request = store.outgoing(ctx.db, f"AP-{invoice_id}-L{level}")
    for gmail_id in reversed(ctx.mailbox.search(replies_query(request, invoice_id, level), 20)):
        if store.handled(ctx.db, gmail_id):
            continue
        mail = ctx.mailbox.fetch(gmail_id)
        if not_a_reply(ctx, mail, request, invoice_id, level):
            continue
        if approval.base(mail.sender) != approval.base(approver):
            store.save_reply(ctx.db, gmail_id, invoice_id, level, mail.sender, mail.received_at, mail.text, "not_approver")
            print(f"    invoice {invoice_id}  reply from {mail.sender} ignored: the L{level} approver is {approver}")
            continue
        state = graph.invoke(Command(resume={"gmail_id": gmail_id, "sender": mail.sender,
                                             "received_at": mail.received_at, "text": mail.text}), thread(invoice_id),
                             durability=SYNC)
        print(f"    invoice {invoice_id}  L{level} reply: {state['answer'] or 'not read'}"
              + (f" ({state['reason']})" if state.get("reason") else "") + f"  -> {state['status']}")
        if state["answer"] is None:
            return {invoice_id}  # the LLM is unreachable: this reply and later ones wait
        if state["status"] != f"Pending L{level}":
            break  # the invoice moved on
    return set()


def rebuild(graph, invoice_id: int, level: int) -> None:
    """The saved thread of a pending invoice is gone (graph.db lost or reset): make it again from the record, as
    if its request had just been sent, so it waits for its approver's reply. Nothing is sent."""
    graph.update_state(thread(invoice_id), {"invoice_id": invoice_id, "status": f"Pending L{level}", "level": level},
                       as_node="send")
    graph.invoke(None, thread(invoice_id), durability=SYNC)
    print(f"    invoice {invoice_id}  saved thread rebuilt from the record (Pending L{level})")


def chase(ctx: Context, unread: set[int] = frozenset()) -> None:
    """For every invoice still waiting for an approver after the replies were read: a reminder when one is
    due, or the time-out. Then tell the AP team about any reply that came after a time-out. No LLM.
    `unread`: invoices whose approver has answered but the answer could not be read yet: left alone, like the
    invoices held by this pass (an approval whose next request could not be sent is not chased or timed out)."""
    for invoice_id, level in store.pending(ctx.db):
        if invoice_id not in unread and invoice_id not in ctx.held:
            with one_invoice(ctx, invoice_id):
                chase_one(ctx, invoice_id, level)
    for invoice_id in store.timed_out(ctx.db) if not ctx.dry_run else ():
        with one_invoice(ctx, invoice_id):
            late_replies(ctx, invoice_id)


def chase_one(ctx: Context, invoice_id: int, level: int) -> None:
    request = store.outgoing(ctx.db, f"AP-{invoice_id}-L{level}")
    sent, had = datetime.fromisoformat(request["sent_at"]), store.reminders(ctx.db, invoice_id, level)
    action = approval.due(sent, had, ctx.now())
    if action == "remind":
        approver, subject, text, original = send.email(ctx, invoice_id, level)
        reference = f"AP-{invoice_id}-L{level}-R{had + 1}"
        if outbox.deliver(ctx.db, ctx.mailbox, ctx.dry_run, reference, invoice_id, approver, subject,
                          approval.reminder(had + 1, reference, sent, text), original, follows=request["gmail_id"]):
            print(f"    invoice {invoice_id}  reminder {had + 1} of {approval.MAX_REMINDERS} sent to {approver}")
    elif action == "timeout":
        reason = (f"No answer from {request['recipient']} (L{level}) after {approval.TIMEOUT_AFTER.days} days "
                  f"and {had} reminders")
        subject, text = approval.notice("timeout", invoice_id, level, request["recipient"], reason,
                                        store.fields(ctx.db, invoice_id), store.status(ctx.db, invoice_id))
        if outbox.deliver(ctx.db, ctx.mailbox, ctx.dry_run, f"AP-{invoice_id}-TIMEOUT", invoice_id,
                          ctx.ap_address, subject, text) or not ctx.ap_address:
            store.move(ctx.db, invoice_id, "Timed out", reason)
            print(f"    invoice {invoice_id}  -> Timed out\n        {reason}")


def late_replies(ctx: Context, invoice_id: int) -> None:
    level = store.last_level(ctx.db, invoice_id)
    request = store.outgoing(ctx.db, f"AP-{invoice_id}-L{level}")
    approver = request["recipient"]
    for gmail_id in reversed(ctx.mailbox.search(replies_query(request, invoice_id, level), 20)):
        if store.handled(ctx.db, gmail_id):
            continue
        mail = ctx.mailbox.fetch(gmail_id)
        if not_a_reply(ctx, mail, request, invoice_id, level):
            continue
        late = approval.base(mail.sender) == approval.base(approver)
        said = classify.newest(mail.text)
        if late:
            subject, text = approval.notice("late", invoice_id, level, approver, said,
                                            store.fields(ctx.db, invoice_id), store.status(ctx.db, invoice_id))
            outbox.deliver(ctx.db, ctx.mailbox, False, f"AP-{invoice_id}-LATE-{gmail_id}", invoice_id,
                           ctx.ap_address, subject, text)
            print(f"    invoice {invoice_id}  reply after the time-out passed to {ctx.ap_address}; still Timed out")
        store.save_reply(ctx.db, gmail_id, invoice_id, level, mail.sender, mail.received_at, said,
                         "late" if late else "not_approver")


def send_alerts(ctx: Context) -> None:
    """Tell the AP team, once per invoice, that it needs review."""
    for invoice_id in store.to_alert(ctx.db) if ctx.ap_address else ():
        subject, text = approval.alert(invoice_id, store.fields(ctx.db, invoice_id), store.status(ctx.db, invoice_id),
                                       store.invoice(ctx.db, invoice_id)["filename"])
        with one_invoice(ctx, invoice_id):
            if outbox.deliver(ctx.db, ctx.mailbox, ctx.dry_run, f"AP-{invoice_id}-REVIEW", invoice_id, ctx.ap_address,
                              subject, text):
                print(f"    invoice {invoice_id}  alert sent to {ctx.ap_address}")


def run(ctx: Context, query: str, limit: int, quiet: bool = False) -> int:
    """One pass of the intake graph: up to `limit` emails that are not in the record yet, oldest first. A
    failed decision stops the pass; that email is not recorded, so the next pass starts it again.
    `quiet`: print nothing when there was nothing new."""
    emails = invoices = decided = waiting = 0
    try:
        for update in build_intake(ctx).stream({"query": query, "limit": limit}, {"max_concurrency": 1},
                                               stream_mode="updates"):
            waiting = update.get("gmail", {}).get("waiting", waiting)
            for e in update.get("email", {}).get("emails", []):
                decided += 1
                emails += e["is_invoice"]
                invoices += len(e["invoices"])
                print(line(e["is_invoice"], e["probability"], e["subject"], e["sender"]))
                for i in e["invoices"]:
                    print(f"    attachment  {i['filename'] or '(no name)'}  saved as {i['document']}")
    except (decide.NoKey, requests.RequestException) as e:
        print(f"The decision API could not be asked: {e}\nStopped after {decided} emails; run again to carry on")
        return 1
    if decided or not quiet:
        print(f"\n{decided} new emails: {emails} invoice, {decided - emails} not invoice; "
              f"{invoices} attachments recorded" + (f"; {waiting} more waiting" if waiting else ""))
    return 0


def read_attachments(ctx: Context, quiet: bool = False) -> int:
    """Take every attachment that has no status yet through the invoice graph: read it, then check it. A
    failed call stops the run; that attachment is not counted as failed, so the next run reads it.
    `quiet`: print nothing when there was nothing to do."""
    graph = build_invoice(ctx)
    todo = store.to_process(ctx.db)
    counts = {}
    for done, invoice_id in enumerate(todo):
        name = store.invoice(ctx.db, invoice_id)["filename"] or "(no name)"
        try:
            state = graph.invoke({"invoice_id": invoice_id}, thread(invoice_id), durability=SYNC)
        except (decide.NoKey, requests.RequestException) as e:
            print(f"The LLM could not be asked: {e}\nStopped after {done} attachments; run again to carry on")
            return 1
        except (HttpError, approval.NoApprover) as e:  # this one waits for the next pass; the others carry on
            ctx.held.append(invoice_id)
            print(f"    {name}  held until the next pass: {e}")
            continue
        f, status = state.get("fields"), state.get("status", "will be tried again")
        counts[status] = counts.get(status, 0) + 1
        if f is None:
            print(f"    {name}  could not be read: {state['error']}  -> {status}")
        elif f["document_type"] == "not_an_invoice":
            print(f"    {name}  -> {status}")
        else:
            kind = (f["document_type"] or "unknown type").replace("_", " ")
            shown = [f[k] or "-" for k in ("vendor_name", "invoice_number", "currency", "total_amount")]
            print(f"    {name}  {kind}  {shown[0]}  {shown[1]}  {shown[2]} {shown[3]}  -> {status}")
        if state.get("flag_reason"):
            print(f"        {state['flag_reason']}")
    if todo or not quiet:
        print(f"\n{len(todo)} attachments processed" + "".join(f"; {n} {status}" for status, n in counts.items()))
    return 0


if __name__ == "__main__":
    from dotenv import find_dotenv, load_dotenv
    # Keys come from the nearest .env, looking in the current folder and then the folders above it.
    load_dotenv(find_dotenv(usecwd=True))
    sys.exit(main(sys.argv[1:]))
