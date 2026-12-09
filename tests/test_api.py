# full flow through the api: upload -> worker -> fix -> search
import time

import pytest
from fastapi.testclient import TestClient

import database

LEDGER_CSV = b"""Invoice No,Invoice Date,Supplier,Customer,Subtotal,Tax,Total,Currency
INV-100,2025-03-01,Acme Supplies,City Clinic,100.00,10.00,110.00,USD
INV-101,2025-03-02,Acme Supplies,City Clinic,50.00,5.00,60.00,USD
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    # empty temp database for every test
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "test.db")
    import main
    monkeypatch.setattr(main, "UPLOAD_DIR", tmp_path)
    with TestClient(main.app) as test_client:  # starts tables + workers
        yield test_client


def wait_until_done(client, document_id, seconds=30):
    for _ in range(seconds * 4):
        status = client.get(f"/api/documents/{document_id}").json()["status"]
        if status not in ("queued", "processing"):
            return status
        time.sleep(0.25)
    raise AssertionError("document was not processed in time")


def test_upload_process_correct_and_search(client):
    # 1. upload: answered at once with 202, status queued
    response = client.post("/api/documents", files={"files": ("ledger.csv", LEDGER_CSV, "text/csv")})
    assert response.status_code == 202
    document_id = response.json()["documents"][0]["id"]

    # 2. the background worker processes it; INV-101 has 50 + 5 = 55, not 60 -> needs review
    assert wait_until_done(client, document_id) == "needs_review"
    invoices = client.get("/api/invoices", params={"needs_review": True}).json()
    assert [i["invoice_number"] for i in invoices] == ["INV-101"]
    assert invoices[0]["issues"][0]["code"] == "TOTAL_MISMATCH"

    # 3. a human corrects the total -> checks run again -> no longer needs review
    fixed = client.patch(f"/api/invoices/{invoices[0]['id']}", json={"total": 55.0}).json()
    assert fixed["needs_review"] is False

    # 4. keyword search finds the document
    results = client.get("/api/search", params={"q": "Acme", "mode": "keyword"}).json()
    assert results and results[0]["document_id"] == document_id


def test_fake_file_is_rejected_at_upload(client):
    response = client.post("/api/documents", files={"files": ("x.pdf", b"not a pdf at all", "application/pdf")})
    result = response.json()["documents"][0]
    assert result["accepted"] is False


def test_unknown_document_gives_404(client):
    assert client.get("/api/documents/does-not-exist").status_code == 404


def upload(client, name, content):
    response = client.post("/api/documents", files={"files": (name, content, "application/octet-stream")})
    return response.json()["documents"][0]


def test_upload_many_files_at_once(client):
    files = [("files", ("a.csv", LEDGER_CSV, "text/csv")),
             ("files", ("b.txt", b"hello", "text/plain"))]
    results = client.post("/api/documents", files=files).json()["documents"]
    assert [r["accepted"] for r in results] == [True, False]  # .txt is not allowed


def test_failed_job_can_be_reprocessed(client, tmp_path):
    document_id = upload(client, "ledger.csv", LEDGER_CSV)["id"]
    assert wait_until_done(client, document_id) == "needs_review"

    # break the stored file, reprocess -> failed with a reason
    stored = client.get(f"/api/documents/{document_id}").json()["stored_path"]
    open(stored, "wb").close()
    assert client.post(f"/api/documents/{document_id}/reprocess").status_code == 202
    assert wait_until_done(client, document_id) == "failed"
    assert "empty" in client.get(f"/api/documents/{document_id}").json()["error"].lower()

    # put the file back, reprocess again -> works
    with open(stored, "wb") as f:
        f.write(LEDGER_CSV)
    client.post(f"/api/documents/{document_id}/reprocess")
    assert wait_until_done(client, document_id) == "needs_review"

    # every step is in the processing history
    events = [step["event"] for step in client.get(f"/api/documents/{document_id}").json()["history"]]
    assert events[0] == "uploaded"
    assert events.count("reprocess requested") == 2
    assert "failed" in events


def test_correction_is_recorded_in_history(client):
    document_id = upload(client, "ledger.csv", LEDGER_CSV)["id"]
    wait_until_done(client, document_id)
    invoice = client.get("/api/invoices", params={"invoice_number": "INV-101"}).json()[0]
    client.patch(f"/api/invoices/{invoice['id']}", json={"total": 55.0})
    history = client.get(f"/api/documents/{document_id}").json()["history"]
    assert history[-1]["event"] == "corrected"
    assert "total: 60.0 -> 55.0" in history[-1]["details"]


def test_invoice_filters(client):
    wait_until_done(client, upload(client, "ledger.csv", LEDGER_CSV)["id"])
    assert len(client.get("/api/invoices", params={"supplier": "acme"}).json()) == 2
    assert len(client.get("/api/invoices", params={"min_total": 100}).json()) == 1
    assert client.get("/api/invoices", params={"supplier": "nobody"}).json() == []


def test_semantic_search_finds_meaning_not_just_words(client):
    wait_until_done(client, upload(client, "ledger.csv", LEDGER_CSV)["id"])
    results = client.get("/api/search", params={"q": "medical centre bills", "mode": "semantic"}).json()
    assert results  # "City Clinic" is close in meaning even though no word matches
    assert client.get("/api/search", params={"q": "x", "mode": "magic"}).status_code == 400


def test_cross_verify_finds_a_disagreement(client):
    # same invoice in two files, but the second file has a different total
    other = LEDGER_CSV.replace(b"110.00,USD", b"120.00,USD")
    wait_until_done(client, upload(client, "ledger.csv", LEDGER_CSV)["id"])
    wait_until_done(client, upload(client, "copy.csv", other)["id"])
    report = {row["invoice_number"]: row for row in client.get("/api/cross-verify").json()}
    assert report["INV-100"]["differences"] == ["total"]
    assert report["INV-101"]["consistent"] is True


def test_delete_removes_everything(client):
    document_id = upload(client, "ledger.csv", LEDGER_CSV)["id"]
    wait_until_done(client, document_id)
    assert client.delete(f"/api/documents/{document_id}").status_code == 204
    assert client.get(f"/api/documents/{document_id}").status_code == 404
    assert client.get("/api/invoices").json() == []


def test_sheet_without_invoices_says_why(client):
    # sales figures, not invoices: no invoice-number column -> not a silent "completed"
    sales = b"Month,Region,Units Sold,Sales Revenue\n2025-01,Central,1038,15628.61\n2025-02,North,990,14100.20\n"
    response = client.post("/api/documents", files={"files": ("sales.csv", sales, "text/csv")})
    document_id = response.json()["documents"][0]["id"]

    assert wait_until_done(client, document_id) == "needs_review"
    document = client.get(f"/api/documents/{document_id}").json()
    assert document["invoices"] == []
    assert "no invoice-number column" in document["error"]
    assert "Region" in document["error"]
    assert "2 rows in" in document["history"][-1]["details"]  # tells the user which columns it saw
