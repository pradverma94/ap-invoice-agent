"""Step 7: the checks, the master-data match, duplicates and the status. Plain code, nothing faked but the LLM."""
import pytest

from invoice_agent.__main__ import main
from invoice_agent.core import checks, gmail, match, store, validate
from invoice_agent.graph.build import build_email, build_invoice, thread
from invoice_agent.graph.state import Context
from tests.test_gmail import FakeService, raw

VENDORS = match.load("masters", match.VENDOR_FILE, match.VENDOR_COLUMNS)
PROPERTIES = match.load("masters", match.PROPERTY_FILE, match.PROPERTY_COLUMNS)
GOOD = {"vendor_name": "Kessel & Sohn Heizungstechnik KG", "invoice_number": "KS-88213",
        "invoice_date": "2026-11-20", "due_date": None, "payment_terms_days": 30, "currency": "EUR",
        "net_amount": "4200.00", "tax_amount": "798.00", "total_amount": "4998.00",
        "iban": "DE89370400440532013000", "property_name": "Rheinblick Tower", "delivery_address": None,
        "document_type": "invoice"}


def check(fields, earlier=lambda key, vendor_code: []):
    return validate.validate(fields, VENDORS, PROPERTIES, earlier)


def before(status="New", **change):
    """An `earlier` that knows one invoice, id 7: GOOD with `change`."""
    return lambda key, vendor_code: [{"id": 7, "status": status, "duplicate_key": "V002|KS88213",
                                      "fields": {**GOOD, **change}}]


def test_a_clean_invoice_is_new_with_its_codes_and_a_computed_due_date():
    assert check(GOOD) == {"status": "New", "flag_reason": None, "vendor_code": "V002", "property_code": "P002",
                           "due_date": "2026-12-20", "duplicate_key": "V002|KS88213", "supersedes": None}


def test_a_printed_due_date_wins_over_the_payment_terms():
    assert check({**GOOD, "due_date": "2026-12-01"})["due_date"] == "2026-12-01"


@pytest.mark.parametrize("change, reason", [
    ({"total_amount": "5000.00"}, "Total 5,000.00 does not equal Net 4,200.00 + Tax 798.00"),
    ({"invoice_number": None}, "Invoice Number could not be read"),
    ({"net_amount": None}, "Net Amount could not be read"),
    ({"payment_terms_days": None}, "Due Date is not on the invoice and cannot be computed from payment terms"),
    ({"property_name": None}, "Property Name could not be read; Property not found in the property master by name or address"),
    ({"property_name": "Somewhere Else"}, "Property not found in the property master by name or address"),
    ({"property_name": None, "delivery_address": "Parkallee 40, 80333 Muenchen"},
     "Property matches 2 properties (P003, P004): no single match"),
    ({"iban": "DE89370400440532013009"},
     "Bank Account DE89370400440532013009 failed the IBAN checksum and was left blank"),
    ({"iban": "DE13701500000098765432"},  # a real vendor's account, but not this vendor's: matched by account
     None),
    ({"iban": "DE02120300000000202051"},  # valid, on nobody's file: the bank-change case
     "Bank Account DE02120300000000202051 is not on file for vendor V002 (matched by name only): confirm the bank details"),
    ({"iban": None, "vendor_name": "Blitz Elektro"},
     "Bank Account could not be read; Vendor not found in the vendor master by bank account or name"),
    ({"document_type": None}, "Document type could not be read"),
])
def test_what_gets_flagged_and_why(change, reason):
    result = check({**GOOD, **change})
    assert result["flag_reason"] == reason and result["status"] == ("Needs review" if reason else "New")


def test_the_vendor_is_matched_by_bank_account_before_name():
    assert check({**GOOD, "iban": "DE13701500000098765432"})["vendor_code"] == "V003"
    assert check({**GOOD, "iban": None})["vendor_code"] == "V002"  # the name is the fallback


@pytest.mark.parametrize("kind, reason", [("credit_note", "Credit note: recorded, not sent for approval"),
                                          ("reminder", "Payment reminder: recorded, not sent for approval")])
def test_a_credit_note_or_reminder_is_flagged_and_takes_no_part_in_matching(kind, reason):
    assert check({**GOOD, "document_type": kind}, lambda key, vendor_code: pytest.fail("looked for a duplicate")) == {
        "status": "Needs review", "flag_reason": reason, "vendor_code": None, "property_code": None,
        "due_date": None, "duplicate_key": None, "supersedes": None}


def test_a_file_that_is_not_an_invoice_is_closed_without_a_flag():
    blank = {k: None for k in GOOD} | {"document_type": "not_an_invoice"}
    assert check(blank)["status"] == "Not an invoice" and check(blank)["flag_reason"] is None


def test_a_file_that_was_never_read_is_flagged_for_a_person():
    assert check(None)["status"] == "Needs review" and "read it by hand" in check(None)["flag_reason"]


def test_a_duplicate_names_the_earlier_invoice():
    result = check(GOOD, before())
    assert result["status"] == "Needs review" and result["supersedes"] is None
    assert result["flag_reason"] == "Duplicate of invoice 7: same vendor and invoice number"


def test_a_revision_replaces_an_earlier_invoice_that_is_still_in_review():
    result = check(GOOD, before("Needs review", total_amount="5000.00"))
    assert (result["status"], result["flag_reason"], result["supersedes"]) == ("New", None, 7)


@pytest.mark.parametrize("status", ["New", "Pending L1", "Approved"])
def test_a_revision_of_an_invoice_past_review_is_flagged_with_what_changed(status):
    result = check(GOOD, before(status, total_amount="5000.00", invoice_date="2026-11-19"))
    assert result["supersedes"] is None and result["status"] == "Needs review"
    assert result["flag_reason"] == (f"Revised version of invoice 7 ({status}): Invoice Date 2026-11-19 -> 2026-11-20, "
                                     "Total 5,000.00 -> 4,998.00: a person decides which one stands")


def test_the_same_vendor_total_and_date_under_another_number_is_a_possible_duplicate():
    other = lambda key, vendor_code: [{"id": 7, "status": "New", "duplicate_key": "V002|KS1", "fields": GOOD}]
    result = check({**GOOD, "invoice_number": "KS-88213-R1"}, other)
    assert result["supersedes"] is None and result["flag_reason"] == (
        "Possible duplicate of invoice 7: same vendor, total and invoice date under a different invoice number")
    assert check({**GOOD, "invoice_number": "KS-9", "total_amount": "4998.01", "net_amount": "4200.01"}, other)["status"] == "New"


def test_iban_checksum():
    assert checks.iban_ok("DE89370400440532013000") and not checks.iban_ok("DE89370400440532013001")
    assert not checks.iban_ok("DE89") and not checks.iban_ok("DE89 3704 0044 0532 0130 00")


def test_the_same_invoice_sent_twice_is_new_then_a_duplicate_in_the_record(tmp_path):
    pdf = b"%PDF-1.4 invoice"
    service = FakeService({"m2": raw("Invoice again", attach=[("copy.pdf", "application", "pdf", pdf + b"2")]),
                           "m1": raw("Invoice", attach=[("a.pdf", "application", "pdf", pdf)])})
    ctx = Context(gmail.Gmail(service), store.connect(tmp_path), tmp_path,
                  lambda s, q: {"is_invoice": {"noul": 0.99}}, lambda document: GOOD, VENDORS, PROPERTIES)
    for gmail_id in ("m1", "m2"):
        build_email(ctx).invoke({"gmail_id": gmail_id})
    graph = build_invoice(ctx)
    states = [graph.invoke({"invoice_id": i}, thread(i)) for i in store.to_process(ctx.db)]
    assert [(s["status"], s["flag_reason"]) for s in states] == [
        ("Pending L1", None), ("Needs review", "Duplicate of invoice 1: same vendor and invoice number")]
    rows = ctx.db.execute("SELECT invoice_id, status, vendor_code, property_code, due_date FROM statuses").fetchall()
    assert [tuple(r) for r in rows] == [(1, "Pending L1", "V002", "P002", "2026-12-20"),
                                        (2, "Needs review", "V002", "P002", "2026-12-20")]
    assert store.to_process(ctx.db) == []


def test_the_shape_of_the_invoice_graph():
    ctx = Context(None, None, None, None)
    assert {(e.source, e.target) for e in build_invoice(ctx).get_graph().edges} == {
        ("__start__", "extract"), ("extract", "validate"), ("extract", "__end__"), ("validate", "__end__"),
        ("validate", "wait_fix"), ("wait_fix", "validate"), ("validate", "send"), ("send", "wait_reply"),
        ("send", "__end__"), ("wait_reply", "classify"), ("classify", "decide"), ("decide", "send"),
        ("decide", "wait_reply"), ("decide", "__end__")}


def test_run_without_the_master_files_says_which_one_is_missing(tmp_path, capsys):
    assert main(["--data", str(tmp_path), "--masters", str(tmp_path), "run"],
                connect=lambda secrets: gmail.Gmail(FakeService({}))) == 1
    out = capsys.readouterr().out
    assert "Master file not found" in out and "vendor_master.csv" in out
