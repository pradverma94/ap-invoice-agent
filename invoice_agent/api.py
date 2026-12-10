"""Step 14: the web API. Read-only: it shows the agent's record and answers questions about it.

    GET  /api/summary                    invoices per status, with summed totals
    GET  /api/invoices                   one page of invoices, newest first; filters and `before_id` paging;
                                         the first page also says how many match
    GET  /api/invoices/{id}              one invoice in full, with its approval trail
    GET  /api/invoices/{id}/document     the original file
    POST /api/chat                       a question for the chat assistant
    GET  /api/register                   the rows of invoice_register.xlsx as the file holds them now
    GET  /api/register/download          invoice_register.xlsx itself
    GET  /api/masters/{name}             the vendor or property master (name: vendors, properties)
    GET  /api/masters/{name}/download    that master's CSV file

Every request opens the record read-only and closes it again, so requests share nothing and none can write.
The built dashboard (web/dist), when it exists, is served from the same address.
"""
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Annotated, Callable, Iterator

import requests
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .core import approval, chat, decide, extract, match, queries, register, store
from .graph.build import build_chat

WEB_BUILD = Path(__file__).resolve().parent.parent / "web" / "dist"
MASTER_FILES = {"vendors": (match.VENDOR_FILE, match.VENDOR_COLUMNS),
                "properties": (match.PROPERTY_FILE, match.PROPERTY_COLUMNS)}
INLINE_TYPES = ("application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp", "text/plain")
SUMMARY_MAX_AGE_SECONDS = 30  # the summary reads every invoice, so it is worked out at most this often


class InvoicePage(BaseModel):
    invoices: list[dict]
    matching: int | None = Field(description="how many invoices match the filters; given with the first page only")
    next_before_id: int | None = Field(description="pass as before_id to get the next page; null on the last page")


class Sheet(BaseModel):
    """Rows of a file a person keeps: the register, or a master file."""
    columns: list[str]
    rows: list[dict]
    total: int = Field(description="how many rows the file has")
    sent_to: list[dict] | None = Field(default=None, description=(
        "properties only, one entry per row: the address approval mail really goes to for each approver "
        "column. It differs from the file where the file has a sample address that cannot receive mail. "
        "Null when the agent's mailbox is not known."))


class ChatQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=64,
                                        description="from the previous answer, to continue that conversation")


class ChatAnswer(BaseModel):
    answer: str
    lookups: list[str] = Field(description="the tool calls the assistant made for this answer")
    conversation_id: str


def create_app(data_dir: str | Path, ask_llm: Callable = chat.ask_openrouter, web_build: Path = WEB_BUILD,
               clock: Callable[[], float] = time.monotonic, masters_dir: str | Path = "masters",
               mailbox_address: str | None = None) -> FastAPI:
    data_dir, masters_dir = Path(data_dir), Path(masters_dir)
    app = FastAPI(title="AP invoice agent", docs_url="/api/docs", openapi_url="/api/openapi.json")

    def open_record() -> Iterator[sqlite3.Connection]:
        if not (data_dir / store.FILE).is_file():
            raise HTTPException(503, f"There is no record in {data_dir} yet: run the agent first")
        record = chat.open_record(data_dir)
        try:
            yield record
        finally:
            record.close()

    Record = Annotated[sqlite3.Connection, Depends(open_record)]

    # The chat graph keeps each conversation in this process's memory, under its conversation id. It reads
    # through its own read-only connection, opened on first use.
    conversations = {}

    def chat_graph():
        if "graph" not in conversations:
            conversations["graph"] = build_chat(chat.open_record(data_dir), ask_llm)
        return conversations["graph"]

    latest_summary = {}

    @app.get("/api/summary")
    def summary(record: Record) -> dict:
        if "value" not in latest_summary or clock() - latest_summary["at"] >= SUMMARY_MAX_AGE_SECONDS:
            latest_summary.update(value=queries.status_summary(record), at=clock())
        return latest_summary["value"]

    @app.get("/api/invoices")
    def invoices(record: Record, status: str | None = None, vendor: str | None = None, property: str | None = None,
                 invoice_number: str | None = None, min_total: float | None = None, max_total: float | None = None,
                 page_size: Annotated[int, Query(ge=1, le=queries.MAX_PAGE_SIZE)] = 50,
                 before_id: int | None = None) -> InvoicePage:
        invoice_filter = queries.InvoiceFilter(status, vendor, property, invoice_number, min_total, max_total)
        page, next_before_id = queries.invoice_page(record, invoice_filter, page_size, before_id)
        matching = queries.invoice_count(record, invoice_filter) if before_id is None else None
        return InvoicePage(invoices=page, matching=matching, next_before_id=next_before_id)

    @app.get("/api/invoices/{invoice_id}")
    def invoice(record: Record, invoice_id: int) -> dict:
        found = chat.get_invoice(record, invoice_id)
        if "error" in found:
            raise HTTPException(404, found["error"])
        return found | {"trail": chat.approval_trail(record, invoice_id)["events"],
                        "document_inline": store.invoice(record, invoice_id)["content_type"] in INLINE_TYPES}

    @app.get("/api/invoices/{invoice_id}/document")
    def document(record: Record, invoice_id: int) -> FileResponse:
        row = store.invoice(record, invoice_id)
        path = (data_dir / row["document"]).resolve() if row else None
        if path is None or not path.is_relative_to(data_dir.resolve()) or not path.is_file():
            raise HTTPException(404, f"No document for invoice {invoice_id}")
        # The file came from outside. Only types a browser shows without running anything are shown in the
        # page; everything else (HTML, SVG, ...) is a download, never a page on the dashboard's own address.
        shown = row["content_type"] in INLINE_TYPES
        return FileResponse(path, media_type=row["content_type"] if shown else "application/octet-stream",
                            filename=row["filename"], content_disposition_type="inline" if shown else "attachment",
                            headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/api/register")
    def register_rows(page_size: Annotated[int, Query(ge=1, le=queries.MAX_PAGE_SIZE)] = 50,
                      offset: Annotated[int, Query(ge=0)] = 0) -> Sheet:
        """The register file as it is now, newest row first: what a person sees in Excel, their unsaved-by-the-
        agent edits included. The whole workbook is read for each request; a register is a file for people."""
        try:
            newest_first = list(register.read(data_dir).values())[::-1]
        except register.RegisterError as error:
            raise HTTPException(503, str(error)) from error
        return Sheet(columns=register.COLUMNS, rows=newest_first[offset:offset + page_size], total=len(newest_first))

    @app.get("/api/register/download")
    def register_file() -> FileResponse:
        path = data_dir / register.FILENAME
        if not path.is_file():
            raise HTTPException(404, "There is no register yet: run the agent first")
        return FileResponse(path, filename=register.FILENAME)

    def master(name: str) -> tuple[str, tuple[str, ...]]:
        if name not in MASTER_FILES:
            raise HTTPException(404, f"There is no master file {name}: use one of {', '.join(MASTER_FILES)}")
        return MASTER_FILES[name]

    @app.get("/api/masters/{name}")
    def master_rows(name: str) -> Sheet:
        filename, required_columns = master(name)
        try:
            rows = match.load(masters_dir, filename, required_columns)
        except match.MasterDataError as error:
            raise HTTPException(503, str(error)) from error
        sent_to = None
        if name == "properties" and mailbox_address:
            sent_to = [{column: address for column, address in property_row.items() if column.endswith("_approver")}
                       for property_row in approval.reachable(rows, mailbox_address)]
        return Sheet(columns=list(rows[0]) if rows else list(required_columns), rows=rows, total=len(rows),
                     sent_to=sent_to)

    @app.get("/api/masters/{name}/download")
    def master_file(name: str) -> FileResponse:
        filename, _ = master(name)
        if not (masters_dir / filename).is_file():
            raise HTTPException(404, f"Master file not found: {masters_dir / filename}")
        return FileResponse(masters_dir / filename, media_type="text/csv", filename=filename)

    @app.post("/api/chat")
    def ask(body: ChatQuestion) -> ChatAnswer:
        if not (data_dir / store.FILE).is_file():
            raise HTTPException(503, f"There is no record in {data_dir} yet: run the agent first")
        conversation_id = body.conversation_id or uuid.uuid4().hex
        try:
            state = chat_graph().invoke({"messages": [{"role": "user", "content": body.question}], "rounds": 0},
                                        {"configurable": {"thread_id": conversation_id}})
        except (decide.NoKey, requests.RequestException, extract.Unreadable) as error:
            raise HTTPException(503, f"The assistant could not be reached: {error}") from error
        messages = state["messages"]
        this_turn = messages[max(i for i, m in enumerate(messages) if m["role"] == "user"):]
        lookups = [f"{call['function']['name']} {call['function']['arguments']}"
                   for message in this_turn for call in message.get("tool_calls", ())]
        return ChatAnswer(answer=messages[-1]["content"] or "(no answer)", lookups=lookups,
                          conversation_id=conversation_id)

    if (web_build / "index.html").is_file():
        @app.get("/{path:path}", include_in_schema=False)
        def dashboard(path: str) -> FileResponse:
            """A built file when the path names one; otherwise the page, which does its own routing."""
            if path.startswith("api/"):
                raise HTTPException(404, "Not found")
            asked = (web_build / path).resolve()
            is_file = path and asked.is_relative_to(web_build.resolve()) and asked.is_file()
            return FileResponse(asked if is_file else web_build / "index.html")

    return app
