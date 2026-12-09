# the api. run from this folder:
#   python -m uvicorn main:app --port 8001
# then http://127.0.0.1:8001/docs shows every endpoint
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import database
import search
import worker
from extractor import FIELDS, GEMINI_MODEL, Invoice, LineItem, ai_is_available
from reader import BadFile, detect_type
from validator import needs_review, validate

UPLOAD_DIR = database.DATA_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)
MAX_FILE_MB = 50


# runs on startup (before yield) and on shutdown (after)
@asynccontextmanager
async def lifespan(app):
    database.create_tables()
    worker.start_workers(how_many=2)
    yield
    worker.stop_workers()


app = FastAPI(title="JachAI One", lifespan=lifespan)


# ---------- health and dashboard ----------

@app.get("/api/health")
def health():
    if ai_is_available():
        ai = f"rules + {GEMINI_MODEL}"
    else:
        ai = "rules (no API key)"
    return {"status": "ok", "ai": ai}


@app.get("/api/stats")
def stats():
    return database.stats()


# ---------- documents ----------

@app.post("/api/documents", status_code=202)
def upload(files: list[UploadFile] = File(...)):
    # just save + queue. the worker does the real work. 202 = accepted, not done yet
    results = []
    for upload_file in files:
        # save with a random name, never trust the user's filename as a path
        original_name = Path(upload_file.filename or "upload").name
        stored_path = UPLOAD_DIR / f"{uuid.uuid4().hex}{Path(original_name).suffix.lower()}"
        with open(stored_path, "wb") as output:
            shutil.copyfileobj(upload_file.file, output)

        size_mb = stored_path.stat().st_size / (1024 * 1024)
        if size_mb > MAX_FILE_MB:
            stored_path.unlink()
            results.append({"filename": original_name, "accepted": False, "error": f"Larger than {MAX_FILE_MB} MB"})
            continue

        # reject fake / broken files right away
        try:
            detect_type(stored_path)
        except BadFile as error:
            stored_path.unlink()
            results.append({"filename": original_name, "accepted": False, "error": str(error)})
            continue

        document_id = database.add_document(original_name, stored_path)
        results.append({"filename": original_name, "accepted": True, "id": document_id, "status": "queued"})
    return {"documents": results}


@app.get("/api/documents")
def list_documents():
    return database.list_documents()


def find_document_or_404(document_id):
    document = database.get_document(document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return document


@app.get("/api/documents/{document_id}")
def get_document(document_id: str):
    document = find_document_or_404(document_id)
    document["pages"] = database.get_pages(document_id)
    document["invoices"] = database.list_invoices(document_id=document_id)
    document["history"] = database.get_history(document_id)
    return document


@app.get("/api/documents/{document_id}/file")
def download_original(document_id: str):
    document = find_document_or_404(document_id)
    return FileResponse(document["stored_path"], filename=document["filename"])


@app.post("/api/documents/{document_id}/reprocess", status_code=202)
def reprocess(document_id: str):
    find_document_or_404(document_id)
    database.clear_results(document_id)
    return {"id": document_id, "status": "queued"}


@app.delete("/api/documents/{document_id}", status_code=204)
def delete(document_id: str):
    document = find_document_or_404(document_id)
    Path(document["stored_path"]).unlink(missing_ok=True)
    database.delete_document(document_id)


# ---------- invoices ----------

@app.get("/api/invoices")
def list_invoices(supplier: str | None = None, invoice_number: str | None = None,
                  needs_review: bool | None = None, min_total: float | None = None, max_total: float | None = None):
    # e.g. /api/invoices?supplier=acme&needs_review=true
    return database.list_invoices(supplier=supplier, invoice_number=invoice_number,
                                  needs_review=needs_review, min_total=min_total, max_total=max_total)


@app.get("/api/invoices/{invoice_id}")
def get_invoice(invoice_id: str):
    invoice = database.get_invoice(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


def row_to_invoice(row):
    invoice = Invoice()
    for field in FIELDS:
        setattr(invoice, field, row[field])
    return invoice


class Correction(BaseModel):
    # everything optional, the ui only sends what changed
    invoice_number: str | None = None
    invoice_date: str | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    subtotal: float | None = None
    tax: float | None = None
    total: float | None = None
    currency: str | None = None


@app.patch("/api/invoices/{invoice_id}")
def correct_invoice(invoice_id: str, correction: Correction):
    if database.get_invoice(invoice_id) is None:
        raise HTTPException(status_code=404, detail="Invoice not found")

    # exclude_unset -> only the fields that were sent
    before = database.get_invoice(invoice_id)
    changes = correction.model_dump(exclude_unset=True)
    database.update_invoice(invoice_id, changes)

    # keep a record of who-changed-what (old -> new) in the history
    changed = []
    for field, value in changes.items():
        if field in FIELDS and before[field] != value:
            changed.append(f"{field}: {before[field]} -> {value}")
    if changed:
        database.add_history(before["document_id"], "corrected", "; ".join(changed))

    # check it again after the fix
    stored = database.get_invoice(invoice_id)
    invoice = row_to_invoice(stored)
    for item in stored["line_items"]:
        invoice.line_items.append(LineItem(**item))

    others = []
    for row in database.list_invoices():
        if row["id"] != invoice_id:
            others.append(row_to_invoice(row))

    issues = validate(invoice, others)
    database.replace_issues(invoice_id, issues, needs_review(issues))
    return database.get_invoice(invoice_id)


# ---------- search and cross-verification ----------

@app.get("/api/search")
def search_documents(q: str, mode: str = "hybrid", limit: int = 20):
    if mode not in ("keyword", "semantic", "hybrid"):
        raise HTTPException(status_code=400, detail="mode must be keyword, semantic or hybrid")
    return search.search(q, mode, limit)


@app.get("/api/cross-verify")
def cross_verify():
    return database.cross_verify()


# ---------- serve the react page (after npm run build) ----------
FRONTEND = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if FRONTEND.exists():
    app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
