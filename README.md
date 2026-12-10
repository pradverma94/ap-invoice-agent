# AP Invoice Agent

An AI agent for accounts payable. It reads vendor invoices from a Gmail mailbox, extracts their fields with an
LLM, checks them against master data, keeps an Excel register, and runs the approval chain by email until each
invoice is **Approved**, **Rejected** or **Timed out**. When it is unsure, it flags the invoice for a person
instead of guessing.

![Python 3.13](https://img.shields.io/badge/python-3.13-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1.2-1C3C3C)
![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![Tests](https://img.shields.io/badge/tests-247%20python%20%2B%2022%20web-brightgreen)

> **Design principle: the LLM reads, plain code decides.** An LLM is used only where text must be understood.
> Every decision that can be computed (checks, matching, duplicates, approval levels, reminders, status) is
> plain Python: the same on every run, and tested without a model.

## Demo

| Product walkthrough (3:18, with voice-over) | How the LangGraph graphs flow (3:04, with voice-over) |
|---|---|
| [![Product walkthrough](docs/media/demo-preview.jpg)](https://github.com/pradverma94/ap-invoice-agent/raw/main/docs/media/ap-invoice-agent-demo-voiceover.mp4) | [![LangGraph architecture](docs/media/langgraph-preview.jpg)](https://github.com/pradverma94/ap-invoice-agent/raw/main/docs/media/langgraph-architecture-voiceover.mp4) |
| Four invoices arrive by email; three go to approval, one is flagged, fixed in Excel, reminded and timed out | The intake, invoice and chat graphs, node by node, from START to END |

Click a preview to download and play the video (1080p MP4, 12 to 15 MB each).

![Dashboard](docs/media/dashboard.jpg)

## Contents

- [Features](#features)
- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [Usage](#usage)
- [Dashboard and API](#dashboard-and-api)
- [Reliability](#reliability)
- [Project structure](#project-structure)
- [Tests](#tests)
- [Limitations and roadmap](#limitations-and-roadmap)

## Features

- **Reads mail on a schedule.** Every attachment (PDF, image, text) is one record; logos and spreadsheets are
  recognised and closed; no email is ever processed twice.
- **Extracts, never guesses.** Vendor, invoice number, dates, payment terms, currency, net, tax, total, IBAN,
  property and document type. A value that does not fit its shape is left blank and flagged.
- **Checks with plain code.** IBAN checksum, total = net + tax, due date from terms, vendor by IBAN (name as
  fallback), property by name or address, duplicates and revised invoices.
- **Excel register for people.** `invoice_register.xlsx` with all the required columns. A person corrects a
  flagged row, saves, and the agent carries on at its next pass.
- **Approval by email.** Up to 1,000: L1. Up to 10,000: L1 → L2. Above: L1 → L2 → L3. Approvers simply press
  Reply; the LLM reads approve / reject / question / unclear, and unclear never approves.
- **Reminders and time-out.** Reminders after 2 and 4 days in the same Gmail thread, Timed out after 5.
- **Alerts.** The AP team gets one email per flagged invoice, rejection or time-out.
- **Read-only dashboard and chat.** Status tiles, invoice list, approval trail with the original document, the
  register and master data, and a chat assistant that answers from the record.

## How it works

```mermaid
flowchart TB
  gmail[("Gmail mailbox")]
  intake["Intake graph<br/>gmail → fetch → is_invoice → split → record"]
  invoice["Invoice graph, one thread per attachment<br/>extract → validate → send ⇄ wait_reply → classify → decide"]
  chase["Reminders · time-out · alerts<br/>plain code"]
  record[("agent.db · the record<br/>graph.db · paused threads")]
  masters["vendor_master.csv<br/>property_master.csv"]
  register["invoice_register.xlsx"]
  ui["Dashboard + chat<br/>read-only"]
  gmail -- "new mail" --> intake --> record --> invoice
  masters --> invoice
  invoice -- "requests, alerts" --> gmail
  gmail -- "approver replies" --> invoice
  record --> chase -- "reminders" --> gmail
  record -- "written each pass" --> register
  register -- "corrections" --> invoice
  record -. "read-only" .-> ui
```

Three small [LangGraph](https://github.com/langchain-ai/langgraph) graphs share one SQLite record. Each pass of
`run` goes: intake → read new attachments → apply register corrections → read replies → reminders and
time-outs → alerts → write the register.

### The invoice graph

One saved thread per attachment (`SqliteSaver` on `data/graph.db`). ⏸ marks an `interrupt()` that pauses the
thread until a person acts; it can wait for days and survives restarts.

```mermaid
graph TD
  S([START]) --> extract
  extract -. "failed, attempts left" .-> E([END])
  extract -. "read, or given up" .-> validate
  validate -. "Not an invoice" .-> E
  validate -. "Needs review" .-> wait_fix["wait_fix ⏸"]
  wait_fix -- "a person's corrections" --> validate
  validate -. "New" .-> send
  send -. "request sent" .-> wait_reply["wait_reply ⏸"]
  wait_reply -- "approver's reply" --> classify
  classify --> decide
  decide -. "approved, more levels" .-> send
  decide -. "question / unclear" .-> wait_reply
  decide -. "approved at last level, or rejected" .-> E
```

<details>
<summary>Intake graph and chat graph</summary>

```mermaid
graph TD
  S([START]) --> gmail
  gmail -. "nothing new" .-> E([END])
  gmail -. "one branch per new email" .-> fetch
  fetch --> is_invoice
  is_invoice -. "invoice" .-> split --> record
  is_invoice -. "not invoice" .-> record
  record --> E
```

The intake graph writes to the record only in its last node, in one transaction: an email whose branch was
cut short is not recorded, and the next pass starts it again.

```mermaid
graph TD
  S([START]) --> agent
  agent -. "wants tools" .-> tools --> agent
  agent -. "has its answer" .-> E([END])
```

The chat graph may call four read-only tools (`summary`, `list_invoices`, `get_invoice`, `approval_trail`), at
most 6 rounds per question; the record is opened read-only.
</details>

### What the LLM does and what code does

All LLM calls go through [OpenRouter](https://openrouter.ai) with one key; each model can be replaced with an
environment variable.

| Step | LLM | Model | Plain code around it |
|---|---|---|---|
| Is this an invoice email? | yes | `openai/gpt-6-luna-decisions` (Decisions API) | threshold 0.5; the agent's own mail is skipped by its reference |
| Read an attachment | yes | `openai/gpt-5.4-mini`, low reasoning | strict JSON schema; every value's shape re-checked; 3 attempts, then flagged |
| Read an approver's reply | yes | `openai/gpt-5.4-mini` | quoted text cut off; only replies in the request's thread from that level's approver count |
| Chat | yes | `openai/gpt-5.4-mini` | four typed read-only tools |
| Checks, matching, duplicates, levels, reminders, status, register | no | | all of it |

### Invoice statuses

| Status | Meaning |
|---|---|
| `New` | Read and checked, nothing wrong; about to be sent for approval |
| `Needs review` | A check failed, a credit note or reminder, or unreadable; the reason is in **Flag Reason** |
| `Pending L1` / `L2` / `L3` | Waiting for that level's approver |
| `Approved` · `Rejected` · `Timed out` | Final |
| `Not an invoice` · `Superseded` | A logo or list (no row); replaced by a revised invoice |

## Quick start

**Requirements:** Python 3.13, Node 20+, an [OpenRouter](https://openrouter.ai) API key, and a Gmail account
with a Google Cloud project.

```bash
git clone https://github.com/pradverma94/ap-invoice-agent.git
cd ap-invoice-agent
```

**1. Python environment**

```bash
uv venv -p 3.13 .venv
uv pip install -p .venv -r requirements.txt
```

Without `uv`: `python3.13 -m venv .venv && .venv/bin/pip install -r requirements.txt`.

**2. OpenRouter key.** Copy `.env.example` to `.env` in this folder (`.env` is never committed) and set
`OPENROUTER_API_KEY` to your key:

```bash
cp .env.example .env
```

| Variable | Required | What it is |
|---|---|---|
| `OPENROUTER_API_KEY` | Yes | Your [OpenRouter](https://openrouter.ai/keys) API key, used for every LLM call |
| `EXTRACT_MODEL` | No | Model that reads invoices (default `openai/gpt-5.4-mini`) |
| `CLASSIFY_MODEL` | No | Model that reads approver replies (default `openai/gpt-5.4-mini`) |
| `CHAT_MODEL` | No | Model behind the chat assistant (default `openai/gpt-5.4-mini`) |

**3. Gmail sign-in.** In Google Cloud: create a project, enable the Gmail API, set up the OAuth consent screen
with your mailbox as a test user, and create an OAuth client of type *Desktop app*. Save its JSON file as
`secrets/credentials.json`, then sign in once:

```bash
.venv/bin/python -m invoice_agent gmail-auth             # opens a browser; writes secrets/token.json
.venv/bin/python -m invoice_agent gmail-check --limit 5  # read-only check that the sign-in works
```

**4. Master data.** Edit `masters/vendor_master.csv` (`vendor_code, vendor_name, iban`) and
`masters/property_master.csv` (`property_code, property_name, address, l1_approver, l2_approver, l3_approver`).
Approver addresses on the reserved `.test` domain, as in the samples, become plus-addresses of your own mailbox
(`you+manager.p001@gmail.com`), so the whole flow can be tried on one account.

**5. Start**

```bash
./start.sh
```

This starts the agent (a pass every 60 seconds) and the dashboard at <http://localhost:8000>. Ctrl-C stops
both. On a first run it also creates `.venv` and builds the dashboard. `PORT`, `INTERVAL` (seconds) and
`QUERY` (the Gmail search for incoming invoices) can be set in front:

```bash
PORT=9000 INTERVAL=30 ./start.sh
```

By default it reads only mail the mailbox sent to itself with an attachment; send yourself an invoice PDF to
try it.

## Usage

| Command | What it does |
|---|---|
| `python -m invoice_agent run` | One pass over the mailbox |
| `python -m invoice_agent run --every 30` | A pass every 30 seconds, until Ctrl-C |
| `python -m invoice_agent run --dry-run` | Print every email the pass would send; send none |
| `python -m invoice_agent run --now 2026-12-15T10:00` | Act as if it were that moment (try reminders and the time-out) |
| `python -m invoice_agent serve [--port 8000]` | The read-only dashboard and API |
| `python -m invoice_agent chat "Which invoices need review?"` | Ask about the invoices (no question: a conversation) |
| `python -m invoice_agent skipped` | Emails decided "not invoice", with the probability |
| `python -m invoice_agent gmail-check` / `decide` | Read-only checks of the mailbox and of the invoice decision |

Options of `run`: `--query` (a Gmail search, default `newer_than:30d`), `--limit` (new emails per pass, 10).
`--data`, `--masters` and `--secrets` name other folders and go before the command.

**Where things end up**

| Path | What |
|---|---|
| `data/agent.db` | The agent's record (SQLite): the source of truth |
| `data/graph.db` | Paused LangGraph threads |
| `data/invoice_register.xlsx` | The register for people. To correct a flagged invoice, edit its row, save and close; the next pass checks it again |
| `data/originals/` | Saved attachments, named by content hash |

**Environment variables:** `OPENROUTER_API_KEY` (required); `EXTRACT_MODEL`, `CLASSIFY_MODEL`, `CHAT_MODEL`
replace the models.

## Dashboard and API

`serve` opens the record read-only: no endpoint or button approves, edits or sends. Corrections stay in the
register and approvals stay in email. The page refreshes itself every 15 seconds.

| Endpoint | Returns |
|---|---|
| `GET /api/summary` | Invoices per status, with totals per currency |
| `GET /api/invoices` | A page of invoices, newest first; filters `status`, `vendor`, `property`, `invoice_number`, `min_total`, `max_total` |
| `GET /api/invoices/{id}` | One invoice with its approval trail |
| `GET /api/invoices/{id}/document` | The original file |
| `POST /api/chat` | The chat assistant |
| `GET /api/register`, `/api/register/download` | The register's rows, or the file |
| `GET /api/masters/{vendors\|properties}` | Master data (add `/download` for the CSV) |
| `GET /api/docs` | Interactive API reference |

For front-end work: `cd web && npm run dev` serves the page on its own port against the API on 8000.

## Reliability

| Concern | How it is handled |
|---|---|
| An email read twice | Recorded by Gmail id together with its attachments in one transaction; a cut-short branch is redone |
| An email sent twice | Each email has a reference (`AP-3-L1`) written to an outbox before the send; after a crash the next pass looks in Sent mail first |
| An LLM reading paid twice | Stored at once; a file that cannot be read counts an attempt, an outage counts nothing |
| A wrong reply counted | Only replies in the request's Gmail thread, from that level's approver |
| A crash mid-step | Invoice threads are saved synchronously (`durability="sync"`); a stopped thread is carried on next pass |
| `graph.db` lost | A pending invoice's thread is rebuilt from the record |
| One bad email or invoice | Held until the next pass; the others carry on; a held invoice is not reminded or timed out |
| Two runs at once | One run per data folder (`data/run.lock`) |
| Register open in Excel | Not written while open; the waiting rows are written by the next pass |

## Project structure

```
invoice_agent/
├── __main__.py      CLI and the pass loop
├── api.py           read-only FastAPI app (also serves the built dashboard)
├── graph/           graph wiring (build.py) and typed state (state.py)
├── nodes/           one file per graph node
└── core/            Gmail, OpenRouter calls, checks, matching, approval rules, record, outbox, register
masters/             vendor_master.csv, property_master.csv
tests/               pytest suite: fake Gmail, fake LLMs, fake clock
web/                 React + Vite + TypeScript + TanStack Query dashboard
docs/media/          demo videos and screenshots
start.sh             starts the agent and the dashboard together
```

## Tests

```bash
.venv/bin/python -m pytest          # 247 tests
cd web && npm ci && npm test        # 22 tests
```

The Python tests use a fake Gmail service, a fake Decisions API, fake LLMs and a fake clock, and never touch
the network.

## Limitations and roadmap

- **Security:** the dashboard has no login and listens on `127.0.0.1` only; approver replies are trusted from
  the From header (no SPF/DKIM check). `secrets/`, `.env` and `data/` are never committed.
- **Rules:** approval thresholds ignore currency; an unclear reply is passed to the AP team rather than
  flagging the row.
- **Open review items:** the Sent-mail recovery search has no time bound; register corrections are not yet
  isolated per invoice.
- **Scale:** one SQLite file with fields stored as JSON; a server database, Gmail push notifications instead
  of polling, and a worker queue for extraction are the next steps for production volume.
- **Intake:** the default `start.sh` query reads only mail sent to yourself, for trying it out; set `QUERY`
  for real vendor mail. Keep one data folder per mailbox.
