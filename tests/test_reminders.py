"""Step 12: an approver who does not answer is reminded twice, then the invoice times out. No LLM."""
from datetime import datetime, timedelta, timezone

import pytest

from invoice_agent.__main__ import main
from invoice_agent.core import approval, gmail, register, store
from tests.test_fixes import read_llm
from tests.test_gmail import raw
from tests.test_replies import Case, reply_llm

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
DAY, HOUR = timedelta(days=1), timedelta(hours=1)


@pytest.mark.parametrize("waited, reminders, action", [
    (2 * DAY - HOUR, 0, None), (2 * DAY, 0, "remind"), (3 * DAY, 1, None), (4 * DAY, 1, "remind"),
    (4 * DAY + HOUR, 2, None), (5 * DAY - HOUR, 2, None), (5 * DAY, 2, "timeout"),
    (9 * DAY, 0, "remind"), (9 * DAY, 1, "remind"), (9 * DAY, 2, "timeout"),  # the agent was off: nothing is skipped
])
def test_what_is_due(waited, reminders, action):
    assert approval.due(T0, reminders, T0 + waited) == action


class Late(Case):
    """A Case whose passes run at a chosen number of days after the first one."""
    def at(self, days, *flags):
        when = (datetime.now(timezone.utc) + timedelta(days=days, minutes=1)).isoformat()
        return main(["--data", str(self.tmp_path), "run", "--now", when, *flags],
                    connect=lambda secrets: gmail.Gmail(self.service), ask=lambda s, q: {"is_invoice": {"noul": 0.99}},
                    read=read_llm, reply=reply_llm(self.asked))

    def reg(self):
        r = register.read(self.tmp_path)["1"]
        return r["Status"], r["Reminders Sent"]


def test_two_reminders_then_the_time_out_each_sent_once(tmp_path, capsys):
    case = Late(tmp_path, b"5")
    case.at(1)
    assert case.reg() == ("Pending L1", 0) and len(case.service.sent) == 1
    case.at(2)
    case.at(3)  # nothing new on day 3
    assert case.reg() == ("Pending L1", 1) and [m.to for m in case.service.sent[1:]] == [["ap-test+manager.p002@gmail.com"]]
    request, first = case.service.sent[:2]
    assert first.subject == f"Re: {request.subject}" and request.subject.endswith("[AP-1-L1]")
    assert first.thread_id == request.thread_id == "thread-sent-1"       # the same Gmail thread
    assert first.references == ["<sent-1@mail.gmail.test>", "<sent-1@mail.gmail.test>"]  # In-Reply-To, References
    assert first.text.startswith("Reminder 1 of 2 (AP-1-L1-R1): this invoice has been waiting for your decision since")
    assert "Reply to this email with APPROVE" in first.text and [a.filename for a in first.attachments] == ["inv.pdf"]
    case.at(4)
    assert case.reg() == ("Pending L1", 2) and case.service.sent[2].text.startswith("Reminder 2 of 2 (AP-1-L1-R2)")
    assert case.service.sent[2].thread_id == "thread-sent-1"
    case.at(4.9)
    assert case.reg() == ("Pending L1", 2)
    capsys.readouterr()
    case.at(5)
    assert "invoice 1  -> Timed out" in capsys.readouterr().out
    row = register.read(tmp_path)["1"]
    assert (row["Status"], row["Reminders Sent"], row["Current Approver"]) == ("Timed out", 2, None)
    assert row["Flag Reason"] == "No answer from ap-test+manager.p002@gmail.com (L1) after 5 days and 2 reminders"
    assert case.sent()[3] == ("ap-test+ap@gmail.com", "AP-1-TIMEOUT")
    assert "closed as Timed out" in case.service.sent[3].text
    case.at(6)
    case.at(30)
    assert len(case.service.sent) == 4


def test_a_reply_to_a_reminder_counts_and_stops_the_chasing(tmp_path):
    case = Late(tmp_path, b"5")
    case.at(2)
    case.service.reply("r1", "AP-1-L1", "Approved, sorry for the delay")
    case.at(4)  # the reply is read before the clock is looked at: no second reminder
    assert case.reg() == ("Approved", 1) and len(case.service.sent) == 2
    case.at(9)
    assert len(case.service.sent) == 2


def test_a_new_level_starts_its_own_clock_and_its_own_reminders(tmp_path):
    case = Late(tmp_path, b"1")  # two levels
    case.at(2)
    assert case.reg() == ("Pending L1", 1)
    case.answer("AP-1-L1", "approve")  # L2 is asked now, by the real clock
    assert case.reg() == ("Pending L2", 0)
    case.at(1.5)
    assert case.reg() == ("Pending L2", 0)
    case.at(2)
    assert case.reg() == ("Pending L2", 1) and case.sent()[-1] == ("ap-test+regional.head@gmail.com", "AP-1-L2")
    assert case.service.sent[-1].thread_id == case.service.sent[-2].thread_id != case.service.sent[0].thread_id
    assert "Already approved:\n  L1" in case.service.sent[-1].text


def test_a_question_does_not_stop_the_clock(tmp_path):
    case = Late(tmp_path, b"5")
    case.answer("AP-1-L1", "Which month is this?")
    case.at(2)
    assert case.reg() == ("Pending L1", 1)


def test_after_a_long_break_nothing_is_skipped_one_step_per_pass(tmp_path):
    case = Late(tmp_path, b"5")
    for expected in (("Pending L1", 1), ("Pending L1", 2), ("Timed out", 2), ("Timed out", 2)):
        case.at(10)
        assert case.reg() == expected


def test_a_reply_after_the_time_out_goes_to_the_ap_team_and_approves_nothing(tmp_path, capsys):
    case = Late(tmp_path, b"5")
    for _ in range(3):
        case.at(10)
    case.service.reply("r1", "AP-1-L1", "Approved")
    capsys.readouterr()
    case.at(11)
    assert "reply after the time-out passed to ap-test+ap@gmail.com; still Timed out" in capsys.readouterr().out
    assert case.reg()[0] == "Timed out" and case.asked == []
    assert case.sent()[-1] == ("ap-test+ap@gmail.com", "AP-1-LATE-r1") and "  Approved" in case.service.sent[-1].text
    case.at(12)
    assert len(case.service.sent) == 5
    assert store.connect(tmp_path).execute("SELECT answer FROM replies").fetchone()[0] == "late"


def test_a_dry_run_prints_the_reminder_and_the_time_out_and_changes_nothing(tmp_path, capsys):
    case = Late(tmp_path, b"5")
    capsys.readouterr()
    case.at(2, "--dry-run")
    out = capsys.readouterr().out
    assert "Acting as if it were" in out and "Subject: Re: Approval needed (L1 of 1)" in out and "| Reminder 1 of 2 (AP-1-L1-R1)" in out
    assert case.reg() == ("Pending L1", 0) and len(case.service.sent) == 1


def test_a_reminder_whose_send_was_cut_short_is_found_in_sent_mail_and_not_sent_again(tmp_path):
    case = Late(tmp_path, b"5")
    case.at(2)
    db = store.connect(tmp_path)
    with db:  # as if the run had stopped between Gmail's answer and the record
        db.execute("UPDATE outbox SET gmail_id = NULL, thread_id = NULL, sent_at = NULL WHERE reference = 'AP-1-L1-R1'")
    case.at(2)
    assert len(case.service.sent) == 2 and store.outgoing(db, "AP-1-L1-R1")["gmail_id"] == "sent-2"
