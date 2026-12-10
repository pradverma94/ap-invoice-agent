"""Step 14: the web API over a real record, with FastAPI's test client. The chat LLM is a fake."""
import pytest
from fastapi.testclient import TestClient

from invoice_agent.api import create_app
from openpyxl import load_workbook

from invoice_agent.core import queries, register, store
from tests.test_chat import scripted
from tests.test_fixes import mail
from tests.test_replies import Case


@pytest.fixture
def record_dir(tmp_path):
    """Invoice 1: two levels, L1 approved, waiting for L2. Invoice 2: flagged (total mismatch)."""
    case = Case(tmp_path, b"1")
    case.answer("AP-1-L1", "approve")
    case.service.mails = {"m2": mail("bad", b"2"), **case.service.mails}
    case.run()
    return tmp_path


@pytest.fixture
def client(record_dir, tmp_path):
    return TestClient(create_app(record_dir, web_build=tmp_path / "no-build"))


def test_summary(client):
    assert client.get("/api/summary").json() == {"invoices": 2, "by_status": {
        "Pending L2": {"count": 1, "totals": {"EUR": "4998.00"}}, "Needs review": {"count": 1, "totals": {"EUR": "5000.00"}}}}


def test_summary_is_worked_out_at_most_every_30_seconds(record_dir, tmp_path):
    now = [1000.0]
    client = TestClient(create_app(record_dir, web_build=tmp_path / "no-build", clock=lambda: now[0]))
    assert set(client.get("/api/summary").json()["by_status"]) == {"Pending L2", "Needs review"}
    store.move(store.connect(record_dir), 2, "Rejected")
    now[0] += 29
    assert "Rejected" not in client.get("/api/summary").json()["by_status"]
    now[0] += 1
    assert "Rejected" in client.get("/api/summary").json()["by_status"]


def test_invoice_list_newest_first_with_filters(client):
    page = client.get("/api/invoices").json()
    assert [i["id"] for i in page["invoices"]] == [2, 1] and page["next_before_id"] is None and page["matching"] == 2
    waiting = [(i["waiting_on"], (i["waiting_since"] or "")[:4]) for i in page["invoices"]]
    assert waiting == [(None, ""), ("ap-test+regional.head@gmail.com", "2026")]  # only the pending one waits
    assert page["invoices"][1] == {
        "id": 1, "status": "Pending L2", "flag_reason": None, "vendor_code": "V002", "property_code": "P002",
        "due_date": "2026-12-20", "updated_at": page["invoices"][1]["updated_at"],
        "received_at": "2026-11-30T08:34:00+00:00", "waiting_on": "ap-test+regional.head@gmail.com",
        "waiting_since": page["invoices"][1]["waiting_since"], "document_type": "invoice", "vendor_name": "Kessel & Sohn Heizungstechnik KG",
        "invoice_number": "KS-88213", "invoice_date": "2026-11-20", "currency": "EUR", "total_amount": "4998.00",
        "property_name": "Rheinblick Tower"}
    ids = lambda query: [i["id"] for i in client.get(f"/api/invoices?{query}").json()["invoices"]]
    assert ids("status=Needs review") == [2] and ids("vendor=kessel&min_total=4999") == [2]
    assert ids("invoice_number=88213") == [1] and ids("property=P002&max_total=4998") == [1] and ids("vendor=nobody") == []


def test_paging_walks_every_invoice_once(client):
    first = client.get("/api/invoices?page_size=1").json()
    assert [i["id"] for i in first["invoices"]] == [2] and first["next_before_id"] == 2 and first["matching"] == 2
    second = client.get("/api/invoices?page_size=1&before_id=2").json()
    assert [i["id"] for i in second["invoices"]] == [1] and second["next_before_id"] is None and second["matching"] is None
    assert client.get("/api/invoices?status=needs review").json()["matching"] == 1
    assert client.get("/api/invoices?page_size=0").status_code == 422
    assert client.get(f"/api/invoices?page_size={queries.MAX_PAGE_SIZE + 1}").status_code == 422


def test_totals_leave_out_credit_notes_and_reminders_but_count_them(record_dir, client):
    store.correct(store.connect(record_dir), 2, {"document_type": "credit_note"})
    assert client.get("/api/summary").json()["by_status"]["Needs review"] == {"count": 1, "totals": {}}


def test_a_persons_correction_shows_in_the_list(record_dir, client):
    store.correct(store.connect(record_dir), 2, {"total_amount": "4998.00", "vendor_name": "Corrected GmbH"})
    listed = client.get("/api/invoices?vendor=corrected").json()["invoices"]
    assert [(i["id"], i["total_amount"]) for i in listed] == [(2, "4998.00")]


def test_one_invoice_with_its_trail(client):
    invoice = client.get("/api/invoices/1").json()
    assert (invoice["status"], invoice["file"], invoice["fields"]["invoice_number"]) == ("Pending L2", "inv.pdf", "KS-88213")
    assert sorted((e["event"], e.get("reference") or e["answer"]) for e in invoice["trail"]) == [
        ("reply", "approve"), ("sent", "AP-1-L1"), ("sent", "AP-1-L2")]
    assert client.get("/api/invoices/99").status_code == 404 and client.get("/api/invoices/abc").status_code == 422


def test_the_original_document(client):
    response = client.get("/api/invoices/1/document")
    assert response.status_code == 200 and response.content.startswith(b"%PDF-1.4")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'inline; filename="inv.pdf"'
    assert client.get("/api/invoices/99/document").status_code == 404


def test_chat_answers_and_continues_a_conversation(record_dir, tmp_path):
    ask, seen = scripted([("summary", {})], "Two invoices.", "The second is ID 2.")
    client = TestClient(create_app(record_dir, ask, tmp_path / "no-build"))
    first = client.post("/api/chat", json={"question": "how many?"}).json()
    assert (first["answer"], first["lookups"]) == ("Two invoices.", ["summary {}"]) and len(first["conversation_id"]) == 32
    second = client.post("/api/chat", json={"question": "and the second?", "conversation_id": first["conversation_id"]}).json()
    assert second == {"answer": "The second is ID 2.", "lookups": [], "conversation_id": first["conversation_id"]}
    assert [m["content"] for m in seen[2] if m["role"] == "user"] == ["how many?", "and the second?"]
    assert client.post("/api/chat", json={"question": ""}).status_code == 422
    assert client.post("/api/chat", json={"question": "x" * 2001}).status_code == 422


def test_chat_says_so_when_the_llm_cannot_be_reached(record_dir, tmp_path):
    import requests

    def down(messages):
        raise requests.ConnectionError("no network")
    response = TestClient(create_app(record_dir, down, tmp_path / "no-build")).post("/api/chat", json={"question": "hi"})
    assert response.status_code == 503 and "could not be reached" in response.json()["detail"]


def test_nothing_in_the_api_writes(client):
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)("/api/invoices/1").status_code == 405
    assert client.get("/api/summary").json()["invoices"] == 2


def test_without_a_record_every_endpoint_says_to_run_the_agent_first(tmp_path):
    client = TestClient(create_app(tmp_path / "empty", web_build=tmp_path / "no-build"))
    for response in (client.get("/api/summary"), client.get("/api/invoices"), client.post("/api/chat", json={"question": "hi"})):
        assert response.status_code == 503 and "run the agent first" in response.json()["detail"]


def test_the_built_dashboard_is_served_and_unknown_paths_get_the_page(record_dir, tmp_path):
    build = tmp_path / "dist"
    (build / "assets").mkdir(parents=True)
    (build / "index.html").write_text("<html>dashboard</html>")
    (build / "assets" / "app.js").write_text("console.log(1)")
    client = TestClient(create_app(record_dir, web_build=build))
    assert client.get("/").text == client.get("/invoices/4").text == "<html>dashboard</html>"
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert client.get("/../agent.db").text == "<html>dashboard</html>"  # nothing outside the build is served
    assert client.get("/api/nope").status_code == 404 and client.get("/api/summary").status_code == 200


def test_the_register_is_shown_as_the_file_holds_it_newest_first(record_dir, client):
    sheet = client.get("/api/register").json()
    assert sheet["columns"] == register.COLUMNS and sheet["total"] == 2
    assert [(r["ID"], r["Invoice Number"], r["Status"]) for r in sheet["rows"]] == [
        ("2", "KS-2", "Needs review"), ("1", "KS-88213", "Pending L2")]
    assert sheet["rows"][1]["Current Approver"] == "ap-test+regional.head@gmail.com" and sheet["rows"][1]["Total"] == 4998.0

    wb = load_workbook(record_dir / register.FILENAME)  # a person types a correction and saves
    wb["Invoices"].cell(row=3, column=register.COLUMNS.index("Total") + 1, value=4998)
    wb.save(record_dir / register.FILENAME)
    assert client.get("/api/register?page_size=1").json()["rows"][0]["Total"] == 4998
    assert [r["ID"] for r in client.get("/api/register?page_size=1&offset=1").json()["rows"]] == ["1"]

    download = client.get("/api/register/download")
    assert download.content[:2] == b"PK" and 'filename="invoice_register.xlsx"' in download.headers["content-disposition"]


def test_a_register_that_cannot_be_read_or_is_not_there_yet(record_dir, client, tmp_path):
    (record_dir / register.FILENAME).write_bytes(b"not a workbook")
    response = client.get("/api/register")
    assert response.status_code == 503 and "cannot be read" in response.json()["detail"]
    empty = TestClient(create_app(tmp_path / "empty", web_build=tmp_path / "no-build"))
    assert empty.get("/api/register").json() == {"columns": register.COLUMNS, "rows": [], "total": 0, "sent_to": None}
    assert empty.get("/api/register/download").status_code == 404


def test_the_master_files_are_shown_and_downloaded(record_dir, tmp_path):
    client = TestClient(create_app(record_dir, web_build=tmp_path / "no-build", masters_dir="masters"))
    properties = client.get("/api/masters/properties").json()
    assert properties["columns"] == ["property_code", "property_name", "address", "l1_approver", "l2_approver", "l3_approver"]
    assert properties["total"] == len(properties["rows"]) >= 4 and properties["rows"][0]["property_code"] == "P001"
    assert properties["sent_to"] is None  # the mailbox is not known: nothing is claimed
    known = TestClient(create_app(record_dir, web_build=tmp_path / "no-build", masters_dir="masters",
                                  mailbox_address="ap-test@gmail.com")).get("/api/masters/properties").json()
    assert known["rows"][0]["l1_approver"] == "manager.p001@example-realty.test"  # the file, unchanged
    assert known["sent_to"][0] == {"l1_approver": "ap-test+manager.p001@gmail.com",
                                   "l2_approver": "ap-test+regional.head@gmail.com", "l3_approver": "ap-test+cfo@gmail.com"}
    vendors = client.get("/api/masters/vendors").json()
    assert vendors["sent_to"] is None
    assert vendors["columns"] == ["vendor_code", "vendor_name", "iban"] and vendors["rows"][0]["vendor_code"] == "V001"
    download = client.get("/api/masters/vendors/download")
    assert download.text.startswith("vendor_code,vendor_name,iban") and "vendor_master.csv" in download.headers["content-disposition"]
    assert client.get("/api/masters/secrets").status_code == client.get("/api/masters/secrets/download").status_code == 404
    missing = TestClient(create_app(record_dir, web_build=tmp_path / "no-build", masters_dir=tmp_path / "none"))
    assert missing.get("/api/masters/vendors").status_code == 503 and missing.get("/api/masters/vendors/download").status_code == 404
