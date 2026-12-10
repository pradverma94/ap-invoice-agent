# AP Invoice Agents

The final version of the AP Invoice Agent, rebuilt from scratch in small steps on a real Gmail mailbox.

## Setup

From a clean checkout to a running agent. Every command is run from this folder. You need Python 3.13,
Node 20 or newer, an OpenRouter API key, and a Gmail account with a Google Cloud project.

**1. Python environment**

    uv venv -p 3.13 .venv
    uv pip install -p .venv -r requirements.txt

Without `uv`: `python3.13 -m venv .venv`, then `.venv/bin/pip install -r requirements.txt`.

**2. OpenRouter key.** Create a file named `.env` in this folder or any folder above it (never committed):

    OPENROUTER_API_KEY  (one line: the name, an equals sign, then your OpenRouter key)

The agent loads the nearest `.env` at start. Every LLM call goes to OpenRouter with this one key:

| Where | What it does | Model | Replaced by |
|---|---|---|---|
| `core/decide.py` | is this an invoice email? (Decisions API) | `openai/gpt-6-luna-decisions` | - |
| `core/extract.py` | reads an attachment's invoice fields | `openai/gpt-5.4-mini` | `EXTRACT_MODEL` |
| `core/classify.py` | reads an approver's reply | `openai/gpt-5.4-mini` | `CLASSIFY_MODEL` |
| `core/chat.py` | the read-only chat assistant | `openai/gpt-5.4-mini` | `CHAT_MODEL` |

Checks, matching, duplicates, approval levels, reminders and the register are plain code and use no LLM.

**3. Gmail sign-in.** In Google Cloud, enable the Gmail API, create an OAuth client of type "Desktop app",
and save its JSON file as `secrets/credentials.json` (details in Step 1 below). Then sign in once:

    .venv/bin/python -m invoice_agent gmail-auth          # a browser opens; writes secrets/token.json
    .venv/bin/python -m invoice_agent gmail-check --limit 5   # only reads: proves the sign-in works

**4. Master data.** Edit `masters/vendor_master.csv` (the vendors invoices are matched against) and
`masters/property_master.csv` (the properties, with the approver address of each of the three levels).
An approver address ending in `.test`, as in the sample data, is turned into a plus-address of your own
mailbox (`you+manager.p001@gmail.com`), so sample approval mail arrives in the mailbox the agent reads.
Real addresses are used as they are. Alerts for the AP team go to `you+ap@gmail.com`.

**5. Dashboard build**

    cd web && npm install && npm run build

**6. Run**

    .venv/bin/python -m invoice_agent run --dry-run       # print what a pass would send; send nothing
    .venv/bin/python -m invoice_agent run                 # one pass
    .venv/bin/python -m invoice_agent run --every 30      # a pass every 30 seconds, until Ctrl-C
    .venv/bin/python -m invoice_agent serve               # the dashboard, on http://127.0.0.1:8000
    .venv/bin/python -m invoice_agent chat "Which invoices are waiting for approval?"

Options of `run`:

- `--query` says which emails a pass reads, in Gmail's search syntax. The default, `newer_than:30d`, reads
  everything of the last 30 days. On a mailbox that is not only for invoices, narrow it, for example
  `--query "from:me to:me has:attachment newer_than:2d"`.
- `--limit`: new emails per pass (10).
- `--now 2026-12-15T10:00`: act as if it were that moment, to try reminders (after 2 and 4 days) and the
  time-out (after 5).
- `--data`, `--masters`, `--secrets` name other folders and go before the command:
  `python -m invoice_agent --data other-data run`.

Where things end up: `data/invoice_register.xlsx` is the register for people (close it in Excel before a
pass, or the pass waits to write it), `data/agent.db` is the agent's record, and `data/originals/` holds
the saved attachments. To correct a flagged invoice, edit its row in the register, save and close; the
next pass checks it again.

Cautions: the dashboard has no login and listens on `127.0.0.1` only. `secrets/`, `.env` and `data/` are
never committed. Keep one data folder per mailbox: invoice IDs, and with them the references in email
subjects, start at 1 again in a new folder.

## Start everything

After the setup above (the keys and one Gmail sign-in), one command starts the agent and the dashboard:

    ./start.sh

It runs a pass over the mailbox every 60 seconds and serves the dashboard and chat at http://localhost:8000.
Ctrl-C stops both. On a first run it also creates `.venv` and builds the dashboard. `PORT`, `INTERVAL`
(seconds) and `QUERY` (the Gmail search for incoming invoices; by default only mail the mailbox sent to
itself with an attachment in the last two days) can be set in front: `PORT=9000 INTERVAL=30 ./start.sh`.

## Step 1: Gmail

Once, in Google Cloud: create a project, enable the Gmail API, set up the OAuth consent screen with your test
mailbox as a test user, and create an OAuth client of type "Desktop app". Download its JSON file and save it
as `secrets/credentials.json` (the `secrets/` folder is never committed).

    .venv/bin/python -m invoice_agent gmail-auth                        # sign in in the browser, once
    .venv/bin/python -m invoice_agent gmail-check                       # the last 30 days, 10 emails
    .venv/bin/python -m invoice_agent gmail-check --query "has:attachment" --limit 20

`gmail-check` only reads: it prints the mailbox address and each email's subject, sender, date and
attachments. The sign-in asks for permission to read, label and send mail, so one sign-in covers the later
steps too.

## Step 2: Decision

Says for each email whether it is an invoice email: invoice or not invoice, nothing in between. It asks one
yes/no question to OpenRouter's Decisions API (`openai/gpt-6-luna-decisions`), which returns the probability
of yes; 0.5 or more is an invoice. With no usable answer the email counts as an invoice, so the later checks
see it. It sends the sender, subject, attachment names and the start of the body, not the attachments.

    .venv/bin/python -m invoice_agent decide                            # the last 30 days, 10 emails
    .venv/bin/python -m invoice_agent decide --query "has:attachment" --limit 20

The key is read from `OPENROUTER_API_KEY`, in the environment or in the nearest `.env` (the current folder,
then the folders above it).

`decide` only reads the mailbox and prints one line per email: the answer, the probability, the subject and
the sender.

## Step 3: Never twice

`run` decides the emails it has not seen before and records each one in `data/agent.db` (SQLite), keyed by
Gmail's id. A second run finds nothing new. It takes the oldest unseen emails first, up to `--limit`, and
says how many are still waiting. If the decision API fails, the run stops and that email is not recorded, so
the next run tries it again.

    .venv/bin/python -m invoice_agent run                               # the last 30 days, 10 new emails
    .venv/bin/python -m invoice_agent run --query "has:attachment" --limit 50
    .venv/bin/python -m invoice_agent skipped                           # what was decided "not invoice"

"Not invoice" emails are recorded too, with the probability, so a person can see what was left out. Each
email now also carries Gmail's own receive time, the Message-IDs it answers, and which attachments are shown
inline; later steps need them.

## Step 4: The mail graph

`run` now takes each new email through a LangGraph graph, one node per file in `invoice_agent/nodes/`, wired
in `invoice_agent/graph/build.py`:

    START -> fetch -> is_invoice --(invoice)--> split -> record -> END
                           └──(not invoice)────────────────┘

| Node | What it does | Type |
|---|---|---|
| `fetch` | Reads the email from Gmail | plain code |
| `is_invoice` | Invoice email or not | Decisions API, threshold in plain code |
| `split` | One record per attachment, whatever its type (PDF, image, CSV, logo): nothing is skipped, because extraction reads each file; saves each original under `data/originals/` by content hash | plain code |
| `record` | Writes the email and its invoices to the record in one transaction | plain code |

The graph has no pauses and writes to the record only in its last node, so it has no checkpointer: an email
whose pass was cut short is not recorded, and the next run starts it again. The invoice graph (step 5) will
get one when it gains the nodes that pause for people.

Since step 10, `is_invoice` also keeps the agent's own approval requests and the approvers' replies out of
intake without asking the Decisions API.

## Step 5: Extraction

After the mail graph, `run` reads every attachment of the invoice emails that has not been read yet. Each
file is one record and gets its own LLM call, so an email with two invoices gives two records that cannot
mix. This is the invoice graph, for now one node:

    START -> extract -> END

| Node | What it does | Type |
|---|---|---|
| `extract` | Reads one attachment and stores the result straight away | LLM (`openai/gpt-5.4-mini` through OpenRouter, low reasoning effort), then plain code checks every value |

- **What the file is.** No attachment is skipped before this step, so the LLM first says what it is:
  invoice, credit note, reminder, or not an invoice (a logo, a spreadsheet of hours). "Not an invoice"
  carries no fields and stops here.
- **Never a guess.** A field that is not printed, or whose value has the wrong shape (a date that is not a
  date, an amount with a currency in it), is left blank.
- **Once.** A stored reading is never paid for again. A file that cannot be read (a type the LLM does not
  take, an unusable answer) is tried on 3 runs and then flagged for a person. A failed call (no connection, a
  bad key) is not counted against the file.
- PDFs, images (PNG, JPEG, WebP, GIF) and text files such as CSV are sent; other types are not.
- `EXTRACT_MODEL` in the environment replaces the model.

## Step 6: A pass starts at Gmail, every 30 seconds

The search for new mail is now the first node of the graph, so one run of the intake graph is one pass over
the mailbox, with one branch per new email (the step 4 graph is that branch):

    START -> gmail --(one branch per new email)--> fetch -> is_invoice -> split -> record -> END
                └──(nothing new)────────────────────────────────────────────────────────┘

| Node | What it does | Type |
|---|---|---|
| `gmail` | Asks Gmail for the emails not in the record yet: oldest first, at most `--limit` per pass | plain code |

    .venv/bin/python -m invoice_agent run --every 30                    # a pass, 30 s of sleep, until Ctrl-C

- The timer is a plain loop around the graph. The sleep starts when a pass has finished, so passes never
  overlap, and a pass that finds nothing prints nothing.
- A pass that fails (Gmail or the LLM cannot be reached) is reported and the next pass tries again.
- Only one run works on a data folder at a time: a second one is refused while the first holds
  `data/run.lock`.
- The branches run one after another, not in parallel.

The design from here on is three small graphs over the one record: this intake graph (one run per pass), the
invoice graph (one thread per attachment, which will pause for people), and later a read-only chat graph.

## Step 7: Checks, master data and status

After an attachment is read, plain code judges what was read. No LLM is involved: every answer here can be
computed or looked up, so it is the same on every run. The invoice graph is now:

    START -> extract --(read, or given up)--> validate -> END
                 └──(failed, attempts left: the next pass tries again)──> END

| Node | What it does | Type |
|---|---|---|
| `validate` | Field checks, master-data match, duplicate check; stores the status and the reason | plain code |

| Status | When |
|---|---|
| `New` | Nothing wrong: ready to be sent for approval |
| `Needs review` | Any problem below, with the reason in plain words |
| `Not an invoice` | The file is a logo, a list, a spreadsheet: closed, no flag |

Flagged as `Needs review`:
- a required field is blank, or the total is not net + tax;
- the bank account fails the IBAN checksum (it is then treated as blank);
- there is no due date and none can be computed from the invoice date and payment terms;
- the vendor is not in `masters/vendor_master.csv` by bank account (name is only a fallback), matches
  several vendors, or has the right name with a bank account that is not on file;
- the property is not in `masters/property_master.csv` by name or address, or matches several;
- an earlier invoice has the same vendor and invoice number;
- it is a credit note or a reminder (recorded, never sent for approval);
- the file could not be read after 3 attempts.

`--masters FOLDER` points at other master files. Not built yet: the AP team is not alerted (that comes with
sending mail).

## Step 8: The Excel register

At the end of every pass the agent writes `data/invoice_register.xlsx`: one row per invoice, with the columns
the requirements list plus an `ID` column that ties the row to the record.

- **The record (SQLite) is the source of truth; the register is for people.** It is written from the record
  and can be rebuilt from it.
- **Never twice.** A row is added only when its ID is not in the sheet yet.
- **A person's entry is never overwritten.** What was read from the email and the invoice is written only
  while the cell is blank. Status, Flag Reason, the codes and the approval cells are the agent's and follow
  the record.
- A flagged invoice gets its row with the gaps left blank and the reason in Flag Reason. A bank account that
  fails its checksum is left blank.
- `Approval Levels` (1, 2 or 3, from the total: up to 1,000, up to 10,000, above) and `Current Approver` (the
  property's L1 approver) are filled only for an invoice with nothing wrong.
- A file that is not an invoice gets no row. An invoice email with no attachment gets a flagged row.
- `Document Link` opens the saved original. Columns are found by name, so a column a person adds is left alone.
- **Open in Excel is safe.** While the register is open in Excel the agent does not write it; the waiting
  rows are written by the first pass after it is closed.
- **Sample approvers are reachable.** An approver address on the reserved `.test` domain (the sample master
  data) becomes a plus-address of the agent's own mailbox, e.g. `name+manager.p001@gmail.com`, so approval
  mail lands in the mailbox the agent reads. Real addresses in the property master are used as they are.

## Step 9: A flagged invoice waits, and can move on

Each attachment has its own saved thread in the invoice graph (`data/graph.db`). A flagged invoice pauses:

    START -> extract -> validate --(New, Not an invoice)--> END
                          │    ▲
             (Needs review)    │ (a person's corrections)
                          ▼    │
                         wait_fix ⏸

Three things can happen to a flagged invoice. No LLM is asked for any of them.

| What arrives | What the agent does |
|---|---|
| A person edits the row in the register | The next pass stores the edited cells as corrections (they win over what was read), resumes the invoice and checks it again. It becomes `New`, or stays flagged with the new reason. |
| A later email in the same Gmail thread | Flag Reason gains `Reply received ...: see email "..."`. Nothing in the email is applied: a person reads it and edits the register. The reply gets no row of its own. |
| A revised invoice (same vendor and number, something changed) | It replaces the earlier one when that is still `Needs review`: the old row becomes `Superseded`. When the earlier one is already past review, the new one is flagged with what changed, and a person decides. |

Also flagged, never replaced: the same vendor, total and invoice date under another invoice number
(`Possible duplicate of invoice N`). A newer invoice counts too once it is in approval or decided: correcting an
old row to the number of an invoice already sent out flags the old row as its duplicate.

Editing rules: only rows with Status `Needs review` are read back; a cell that cannot be used (text in an
amount, a date that is not YYYY-MM-DD) is ignored; Due Date can be typed in only while it is blank, otherwise
it follows the invoice. A credit note or reminder stays flagged whatever is edited.

## Step 10: Approval requests and alerts

An invoice with nothing wrong is sent to its first approver and waits for the answer:

    validate --(New)--> send -> wait_reply ⏸

| Node | What it does | Type |
|---|---|---|
| `send` | Emails the L1 approver: the invoice summary, the original attached, a reference such as `[AP-3-L1]` in the subject. Status becomes `Pending L1` | plain code |
| `wait_reply` | Pauses until the approver answers. Reading the answer is the next step | pause |

- **Who approves.** Up to 1,000: L1. Up to 10,000: L1 then L2. Above: L1, L2, L3, from the property's row in
  the property master. A level without an approver flags the invoice instead.
- **Never sent twice.** Every email is written to the `outbox` table under its reference before the send and
  completed after it. If a run died in between, the next one looks for the reference in Gmail's Sent folder
  before sending again.
- **The agent does not read its own mail as invoices.** An email with one of its references in the subject
  (a request, an alert, or a reply to one) is recorded as "not invoice" without asking the Decisions API.
- **Alerts.** Each invoice that needs review is reported once to the AP team, at `name+ap@...` of the mailbox,
  with the reasons.
- **`run --dry-run`** prints every email the pass would send and sends none; the invoices stay `New`, so the
  next real pass sends them.

## Step 11: The approver's reply

Each pass looks in Gmail for replies to every pending request and resumes the invoice with each one. An
email counts as a reply only when it is in the request's own Gmail conversation, which is where Reply puts
it. The reference in the subject alone is not enough: a new email that merely carries `[AP-3-L1]`, or an old
reply from another data folder on the same mailbox, is recorded as ignored and approves nothing.

    wait_reply ⏸ --(a reply)--> classify --> decide --(approved, more levels)--> send (next approver) -> wait_reply ⏸
                                               ├──(approved at the last level, or rejected)--> END
                                               └──(a question, or no clear answer)--> wait_reply ⏸

| Node | What it does | Type |
|---|---|---|
| `classify` | Reads the reply: `approve`, `reject`, `question` or `unclear`, with the reason given | LLM |
| `decide` | Picks what happens next from that answer and the approval chain | plain code |

| Reply | Result |
|---|---|
| Approve, more levels needed | The next approver is asked (`[AP-3-L2]`); Status `Pending L2` |
| Approve, last level | Status `Approved` |
| Reject | Status `Rejected`, the reason in Flag Reason; the AP team is told. Final |
| A question, a condition, or no clear answer | Still pending; the AP team is sent what the approver wrote |

- **Approval only on a clear yes.** A conditional approval is a question. If the LLM cannot be asked, the
  reply is left for the next pass.
- **Only the approver counts.** The sender must be that level's approver (a +tag in either address is
  ignored, so the sample approvers work from one mailbox). Other replies are recorded and ignored.
- **Only the new text is read.** The quoted request below the reply is cut off first.
- **Once.** Every reply dealt with is in the `replies` table with its answer; a reply to a level that is
  already done is never looked at.
- **An interrupted pass loses nothing.** If Gmail fails or the run stops after a reply was read (for example
  while asking the next approver), the next pass carries that invoice on from where it stopped.
- **The next approver sees who approved before them**, with the time, in the request.
- **Rejected is final.** A corrected invoice with the same number is checked like any new invoice; only an
  exact copy of the rejected one is a duplicate.

## Step 12: Reminders and time-out

After the replies are read, each pass looks at every invoice that is still waiting for an approver. Plain
code, no LLM, no new node.

| Since this level's request was sent | What happens |
|---|---|
| 2 days | Reminder 1 to the approver (the request again, with the original attached) |
| 4 days | Reminder 2 |
| 5 days | Status `Timed out`, the reason in Flag Reason; the AP team is told. Final |

- Calendar days. The clock starts again with each new level and does not stop for a question.
- A reply to a reminder counts as the answer. Replies are read before the clock is looked at.
- **In the same thread.** A reminder is sent as a reply to the request, in its Gmail thread and with its
  subject, so the approver sees one conversation and a reply to either one is found.
- Each reminder has its own outbox reference (`AP-6-L1-R1`, in the first line of its text), so none is sent twice. `Reminders Sent` in the
  register shows the count for the level asked last.
- After a long break nothing is skipped: one reminder per pass, then the time-out.
- A reply after the time-out is passed to the AP team; nothing is approved.
- `run --now 2026-12-15T10:00` makes a pass act as if it were that moment, to try all this without waiting.

## Step 13: The chat assistant

    python -m invoice_agent chat "which invoices need review and why?"
    python -m invoice_agent chat          # a conversation; an empty line ends it

The third graph. The LLM answers questions about the invoices and may call four tools; plain code runs them.

    START -> agent --(wants tools)--> tools -> agent ... --(has its answer)--> END

| Tool | Answers |
|---|---|
| `summary` | How many invoices are in each status, and their summed totals |
| `list_invoices` | Invoices filtered by status, vendor, property, invoice number or total |
| `get_invoice` | One invoice in full: the email, the file, every field, status and flag |
| `approval_trail` | Every email the agent sent about it and every approver reply it read, in order |

- **Read-only.** There is no tool that writes, and the record is opened read-only, so no question can change
  anything. Asked to approve or edit, the assistant says where that is done.
- **From the record only.** Every fact comes from a tool; the tool calls are printed above the answer.
- **No SQL from the LLM.** It can only call the four tools with typed arguments; a bad call gets an error back.
- **Memory for the session only.** A conversation is kept in memory while the command runs; nothing is stored.
- At most 6 rounds of tool calls per question. `CHAT_MODEL` in the environment replaces the model.

## Step 14: The web API and dashboard

    cd web && npm ci && npm run build && cd ..     # once, and after changing the page
    python -m invoice_agent serve                  # http://127.0.0.1:8000  (--port P for another port)

Read-only, like the chat: the record is opened read-only for every request, and no endpoint or button
approves, edits or sends. Corrections stay in the register and approvals stay in email.

| Endpoint | Returns |
|---|---|
| `GET /api/summary` | Documents per status, with the invoices' totals per currency (credit notes and payment reminders are counted, their amounts are not added) |
| `GET /api/invoices` | One page of invoices, newest first. Filters: `status`, `vendor`, `property`, `invoice_number`, `min_total`, `max_total`. Paging: `page_size` (1 to 200, default 50) and `before_id`. A pending invoice carries `waiting_on` and `waiting_since`; the first page carries `matching`, the number of invoices that match |
| `GET /api/invoices/{id}` | One invoice in full, with its approval trail |
| `GET /api/invoices/{id}/document` | The original file |
| `POST /api/chat` | `{question, conversation_id?}` to the step 13 assistant; `{answer, lookups, conversation_id}` back |
| `GET /api/register` | The rows of `invoice_register.xlsx` as the file holds them now, newest first (`page_size`, `offset`) |
| `GET /api/register/download` | `invoice_register.xlsx` itself |
| `GET /api/masters/{vendors\|properties}` | That master file's rows; add `/download` for the CSV file |
| `GET /api/docs` | The API's own reference page |

The page (`web/`, React + Vite + TypeScript + TanStack Query) has a tile per status that filters the list; a list that scrolls under a fixed header with "Load more" paging and, for a
pending invoice, who it is waiting on and for how long; one page per invoice (fields, flag, approval trail, with
the original document beside them); and the chat panel, whose answers link to the invoices they name. Times are
shown in your own time zone (UTC on hover). It refreshes itself every 15 seconds. Two more pages make the files handy without opening them: **Register** shows
`invoice_register.xlsx` cell for cell, with a link from a flagged invoice to its row, and **Master data** shows
the property master and the vendor master; each approver shows the address approval mail really goes to (`serve`
asks Gmail for the mailbox address once at start; without a sign-in the file's own addresses are shown). Both offer the file to download and
neither edits it: corrections are still made in the register file itself. `npm run dev` in `web/` serves it on its
own port against the API on 8000; `npm test` runs its tests.

**What scales and what does not.** `core/queries.py` is shared by the API and the chat tools: filtering, counting
and summing are done in SQL, and a list request reads one page by invoice ID however long the list is. Measured
on 500,000 synthetic invoices: any page, or a status filter, 1 to 6 ms; a text filter (vendor, invoice number)
300 to 800 ms because it reads every row; the summary 1.4 s, so the API works it out at most every 30 seconds.
Not built for production load: the record is one SQLite file with the invoice fields stored as JSON (text search
and the summary need real indexed columns in a server database), chat conversations live in one process's
memory, the chat call holds a worker while the LLM answers, and there is no login: it listens on 127.0.0.1 only.

## Tests

    .venv/bin/python -m pytest

Tests use a fake Gmail service, a fake Decisions API and a fake LLM, and never touch the network.

## Steps

| # | Step | Status |
|---|---|---|
| 1 | Gmail: sign in and read messages | done, run against a real mailbox |
| 2 | Decision: is this an invoice email (invoice / not invoice), via OpenRouter's Decisions API | done; on 10 mock invoice emails and 10 other real emails it got all 20 right |
| 3 | Never twice: a SQLite record of every decided email | done; second run on the real mailbox found 0 new |
| 4 | Mail graph (LangGraph): fetch, is_invoice, split, record; originals saved | done; 10 real emails gave 13 attachments, none skipped |
| 5 | Extraction: one LLM call per attachment, fields or "not an invoice" | done; the 13 real attachments were read as 9 invoices, 1 credit note, 1 reminder, 2 not an invoice |
| 6 | Intake starts at `gmail`; `run --every 30`; one run at a time | done; the poller picked up a newly sent email on the real mailbox in 24 s |
| 7 | `validate`: checks, master data, duplicates, status | done; the 15 real attachments gave 5 New, 8 Needs review, 2 Not an invoice |
| 8 | Excel register, one row per invoice, written from the record | done; the real record gave 13 rows, and a second run added none |
| 9 | Saved threads, `wait_fix`, corrections from the register, replies, revised invoices | done; on a copy of the real record a corrected total moved an invoice from Needs review to New |
| 10 | `send`, `wait_reply`, outbox, AP alerts, `--dry-run` | done; 5 approval requests and 8 alerts sent on the real mailbox, none twice |
| 11 | `classify`, `decide`: replies move an invoice through L1, L2, L3 to Approved or Rejected | done; on the real mailbox three invoices were approved through 1, 2 and 3 levels, one rejected, one left pending on a question |
| 12 | Reminders after 2 and 4 days, time-out after 5, `--now` | done; on the real mailbox one invoice got both reminders and timed out |
| 13 | Chat graph: `agent` and four read-only tools; `chat` command | done; six real questions answered from the real record, one refusal to change data |
| 14 | Read-only web API (`serve`) and React dashboard with the chat panel; shared paged SQL queries | done; opened on the real record: tiles, status filter, an invoice with its trail and document, two chat questions |
| 15 | Hand-over: design note, demo script, `start.sh`, README checked from a clean checkout | done |

## Hardening after the end-to-end bug hunt

Four test agents went through the flow on isolated copies with fake mail; the 13 high-severity findings are
fixed, each with a test in `tests/test_hardening.py`.

| Finding | Now |
|---|---|
| An amount typed in the register as `4998,00` was stored as 499,800.00 | Amounts are read as people type them (`4998,00`, `4.998,00`, `4,998.00`); an unclear one is ignored |
| A reference inside an invoice number, or an old reply with the same reference, could approve another invoice | A reply counts only in its request's Gmail conversation |
| Correcting an old row to a number already in approval sent the invoice twice | It is flagged as a duplicate of the later invoice |
| With the LLM down, an approver who had answered was reminded or timed out | An invoice with an unread answer is not chased |
| An unknown character set, a two-line vendor name, a file the LLM service refuses, an email Gmail refuses, or a property taken out of the master stopped every pass | That one email or invoice is read as far as possible, flagged or held (`held until the next pass`), and the others carry on. The pass ends with exit code 1 when something is held |
| A vendor subject such as `[AP-2026-0412]` was skipped as the agent's own mail | Only the agent's own reference shapes are skipped |
| An emailed HTML or SVG file ran as a page of the dashboard | Only PDFs, images and plain text are shown in the page; anything else is a download |
| A reply from someone else was shown as the approver's | The trail shows "Email ignored", who wrote it and why |

After a later code review (`tests/test_review_fixes.py`):

| Finding | Now |
|---|---|
| A process killed right after a reply or a correction was recorded could lose it, leaving the invoice to be chased and timed out | Each step of an invoice thread is saved before the next starts (`durability="sync"`); corrections are stored by `validate`, after the step that took them is saved; a thread stopped in between is carried on |
| An invoice held because its next request could not be sent was still reminded and timed out, losing the approval | Held invoices are not chased in that pass |
| With `graph.db` lost, a pending invoice silently ignored its approver's reply | Its saved thread is rebuilt from the record (`saved thread rebuilt from the record`), and the reply counts |
