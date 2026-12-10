"""Step 11: the approver's reply is read, classified and acted on. Fake Gmail and LLMs."""
import pytest
import requests

from invoice_agent.__main__ import main
from invoice_agent.core import classify, gmail, register, store
from tests.test_fixes import READS, mail, read_llm
from tests.test_gmail import raw
from tests.test_send import Mailbox
from tests.test_validate import GOOD

READS[b"5"] = {**GOOD, "invoice_number": "KS-5", "net_amount": "100.00", "tax_amount": "19.00", "total_amount": "119.00"}
READS[b"6"] = {**GOOD, "invoice_number": "KS-6", "net_amount": "10000.00", "tax_amount": "1900.00", "total_amount": "11900.00"}
QUOTED = "\n\nOn Thu, 10 Dec 2026 at 09:00, <ap-test@gmail.com> wrote:\n> Reply to this email with APPROVE, or with REJECT and the reason.\n"


def reply_llm(asked):
    def ask(text):
        asked.append(text)
        if "approve" in text.lower():
            return {"answer": "approve", "reason": None}
        if "reject" in text.lower():
            return {"answer": "reject", "reason": "Wrong property"}
        if "?" in text:
            return {"answer": "question", "reason": text}
        return {"answer": "unclear", "reason": None}
    return ask


class Case:
    def __init__(self, tmp_path, last):
        self.tmp_path, self.asked, self.n = tmp_path, [], 0
        self.service = Mailbox({"m1": mail("inv", last)})
        self.run()

    def run(self, reply=None):
        return main(["--data", str(self.tmp_path), "run"], connect=lambda secrets: gmail.Gmail(self.service),
                    ask=lambda s, q: {"is_invoice": {"noul": 0.99}}, read=read_llm,
                    reply=reply or reply_llm(self.asked))

    def answer(self, reference, body, sender="AP <ap-test@gmail.com>"):
        """The approver replies to the request with this reference; then a pass runs."""
        self.n += 1
        self.service.reply(f"r{self.n}", reference, body + QUOTED, sender)
        return self.run()

    def row(self):
        r = register.read(self.tmp_path)["1"]
        return r["Status"], r["Current Approver"], r["Flag Reason"]

    def sent(self):
        return [(m.to[0], m.subject.split("[")[1][:-1]) for m in self.service.sent]


def test_one_level_an_approval_approves_the_invoice(tmp_path, capsys):
    case = Case(tmp_path, b"5")
    assert case.row() == ("Pending L1", "ap-test+manager.p002@gmail.com", None)
    assert case.answer("AP-1-L1", "Approved, thanks.") == 0
    assert "invoice 1  L1 reply: approve  -> Approved" in capsys.readouterr().out
    assert case.row() == ("Approved", None, None) and case.asked == ["Approved, thanks."]
    assert case.sent() == [("ap-test+manager.p002@gmail.com", "AP-1-L1")]


def test_three_levels_each_approval_asks_the_next_approver(tmp_path):
    case = Case(tmp_path, b"6")
    case.answer("AP-1-L1", "approve")
    assert case.row() == ("Pending L2", "ap-test+regional.head@gmail.com", None)
    case.answer("AP-1-L1", "approve again")  # a reply to a level that is done: not looked at
    assert case.row()[0] == "Pending L2"
    case.answer("AP-1-L2", "I approve")
    assert case.row() == ("Pending L3", "ap-test+cfo@gmail.com", None)
    case.answer("AP-1-L3", "Approved")
    assert case.row() == ("Approved", None, None)
    assert case.sent() == [("ap-test+manager.p002@gmail.com", "AP-1-L1"), ("ap-test+regional.head@gmail.com", "AP-1-L2"),
                           ("ap-test+cfo@gmail.com", "AP-1-L3")]
    assert "Approval needed (L3 of 3)" in case.service.sent[2].subject and len(case.service.sent[2].attachments) == 1
    db = store.connect(tmp_path)
    assert [tuple(r) for r in db.execute("SELECT level, answer FROM replies ORDER BY level")] == [
        (1, "approve"), (2, "approve"), (3, "approve")]


def test_a_rejection_stops_the_chain_and_tells_the_ap_team_with_the_reason(tmp_path):
    case = Case(tmp_path, b"1")
    case.answer("AP-1-L1", "Reject - this is not our building")
    assert case.row() == ("Rejected", None, "Rejected by ap-test+manager.p002@gmail.com (L1): Wrong property")
    assert case.sent()[1] == ("ap-test+ap@gmail.com", "AP-1-REJECTED")
    assert "Reason: Wrong property" in case.service.sent[1].text
    case.answer("AP-1-L1", "sorry, approved after all")  # final: nothing reopens it
    assert case.row()[0] == "Rejected" and len(case.service.sent) == 2


def test_a_question_keeps_it_pending_goes_to_the_ap_team_once_and_a_later_approval_still_counts(tmp_path):
    case = Case(tmp_path, b"5")
    case.answer("AP-1-L1", "Is this the November service?")
    assert case.row()[0] == "Pending L1"
    assert case.sent()[1] == ("ap-test+ap@gmail.com", "AP-1-L1-NOTE-r1")
    assert "Is this the November service?" in case.service.sent[1].text
    case.run()
    assert len(case.service.sent) == 2 and len(case.asked) == 1  # handled once: not asked or forwarded again
    case.answer("AP-1-L1", "ok will look at it")  # unclear: also forwarded, still pending
    assert case.row()[0] == "Pending L1" and case.sent()[2][1] == "AP-1-L1-NOTE-r2"
    case.answer("AP-1-L1", "Approved")
    assert case.row()[0] == "Approved"


def test_a_reply_from_someone_who_is_not_the_approver_is_ignored(tmp_path, capsys):
    case = Case(tmp_path, b"5")
    case.answer("AP-1-L1", "Approved", sender="someone@else.test")
    assert "reply from someone@else.test ignored: the L1 approver is ap-test+manager.p002@gmail.com" in capsys.readouterr().out
    assert case.row()[0] == "Pending L1" and case.asked == []
    case.run()
    assert "ignored" not in capsys.readouterr().out


def test_only_the_new_text_is_read_and_an_empty_reply_is_unclear_without_asking(tmp_path):
    case = Case(tmp_path, b"5")
    case.answer("AP-1-L1", "")  # only the quoted request, which contains the word APPROVE
    assert case.row()[0] == "Pending L1" and case.asked == []
    assert store.connect(tmp_path).execute("SELECT answer FROM replies").fetchone()[0] == "unclear"


def test_when_the_llm_cannot_be_asked_the_reply_waits_for_the_next_pass(tmp_path, capsys):
    case = Case(tmp_path, b"5")

    def down(text):
        raise requests.ConnectionError("no network")
    case.service.reply("r1", "AP-1-L1", "Approved")
    assert case.run(reply=down) == 0
    assert "L1 reply: not read (The LLM could not be asked: no network)  -> Pending L1" in capsys.readouterr().out
    assert store.connect(tmp_path).execute("SELECT count(*) FROM replies").fetchone()[0] == 0
    case.run()
    assert case.row()[0] == "Approved"


@pytest.mark.parametrize("text, newest", [
    ("Approved\n\nOn Thu, 10 Dec 2026 at 09:00, AP <a@b.c> wrote:\n> APPROVE or REJECT", "Approved"),
    ("Reject.\nWrong site.\n> quoted", "Reject.\nWrong site."),
    ("ok\n-----Original Message-----\nFrom: x", "ok"),
    ("> only a quote", ""),
])
def test_newest_cuts_the_quoted_message(text, newest):
    assert classify.newest(text) == newest


@pytest.mark.parametrize("raw_answer", [{"answer": "yes", "reason": None}, "approve", {}, None])
def test_an_answer_that_is_not_one_of_the_four_is_unclear(raw_answer):
    assert classify.classify("fine", lambda text: raw_answer) == ("unclear", None)


def test_a_reply_to_the_forwarded_question_is_not_taken_as_the_approvers_answer(tmp_path):
    case = Case(tmp_path, b"5")
    case.answer("AP-1-L1", "Is this the November service?")
    case.answer("AP-1-L1-NOTE-r1", "Approved")  # the AP team answering the forwarded question
    assert case.row()[0] == "Pending L1" and len(case.asked) == 1


# --- QA findings ---

def test_a_send_that_fails_after_an_approval_is_finished_by_the_next_pass(tmp_path, capsys):
    import httplib2
    from googleapiclient.errors import HttpError
    case = Case(tmp_path, b"6")
    real, fail = case.service.send, [True]

    def flaky(userId, body):
        if fail.pop() if fail else False:
            raise HttpError(httplib2.Response({"status": 503}), b"backend error")
        return real(userId, body)
    case.service.send = flaky
    assert case.answer("AP-1-L1", "approve") == 1 and case.row()[0] == "Pending L1"
    capsys.readouterr()
    assert case.run() == 0
    assert "invoice 1  carried on after an interrupted pass  -> Pending L2" in capsys.readouterr().out
    assert case.row()[:2] == ("Pending L2", "ap-test+regional.head@gmail.com") and case.sent()[-1][1] == "AP-1-L2"
    case.answer("AP-1-L2", "approve")
    assert case.row()[0] == "Pending L3" and len(case.asked) == 2


def test_a_rejection_notice_that_fails_to_send_is_retried_and_the_invoice_still_ends_rejected(tmp_path):
    import httplib2
    from googleapiclient.errors import HttpError
    case = Case(tmp_path, b"5")
    real, fail = case.service.send, [True]

    def flaky(userId, body):
        if fail.pop() if fail else False:
            raise HttpError(httplib2.Response({"status": 503}), b"backend error")
        return real(userId, body)
    case.service.send = flaky
    assert case.answer("AP-1-L1", "Reject, wrong property") == 1 and case.row()[0] == "Pending L1"
    assert case.run() == 0
    assert case.row()[0] == "Rejected" and case.sent()[-1] == ("ap-test+ap@gmail.com", "AP-1-REJECTED")


def test_after_a_rejection_a_corrected_invoice_with_the_same_number_goes_ahead_and_a_copy_is_a_duplicate(tmp_path):
    READS[b"7"] = {**GOOD, "property_name": "Lindenhof Residences"}
    case = Case(tmp_path, b"1")
    case.answer("AP-1-L1", "Reject - wrong property")
    case.service.mails = {"m3": mail("copy", b"1"), "m2": mail("corrected", b"7"), **case.service.mails}
    case.run()
    rows = register.read(tmp_path)
    assert (rows["2"]["Status"], rows["2"]["Flag Reason"]) == ("Pending L1", None)
    assert rows["3"]["Flag Reason"] == ("Revised version of invoice 2 (Pending L1): Property Name Lindenhof Residences -> "
                                        "Rheinblick Tower: a person decides which one stands")
    case.service.mails = {"m4": mail("corrected again", b"7"), **case.service.mails}
    case.run()
    assert register.read(tmp_path)["4"]["Flag Reason"] == "Duplicate of invoice 2: same vendor and invoice number"


def test_an_exact_copy_of_a_rejected_invoice_is_a_duplicate(tmp_path):
    case = Case(tmp_path, b"1")
    case.answer("AP-1-L1", "Reject - wrong property")
    case.service.mails = {"m2": mail("copy", b"1"), **case.service.mails}
    case.run()
    assert register.read(tmp_path)["2"]["Flag Reason"] == "Duplicate of invoice 1: same vendor and invoice number"


def test_the_next_approver_is_told_who_already_approved(tmp_path):
    case = Case(tmp_path, b"6")
    assert "Already approved" not in case.service.sent[0].text
    case.answer("AP-1-L1", "approve")
    case.answer("AP-1-L2", "approve")
    assert ("Already approved:\n  L1  ap-test+manager.p002@gmail.com  2026-11-30 08:34 UTC\n"
            "  L2  ap-test+regional.head@gmail.com  2026-11-30 08:34 UTC\n") in case.service.sent[2].text
    assert "Already approved:\n  L1  ap-test+manager.p002@gmail.com  2026-11-30 08:34 UTC\n\n" in case.service.sent[1].text
