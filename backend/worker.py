# runs in the background so uploads return right away.
import threading
import time
from pathlib import Path

import database
import search
from extractor import FIELDS, Invoice, extract
from reader import BadFile, read_file
from validator import needs_review, validate


def table_rows_as_pages(rows):
    # spreadsheets don't have pages, so each row becomes one line of text (for search)
    pages = []
    row_number = 0
    for row in rows:
        row_number = row_number + 1
        parts = []
        for column, value in row.items():
            if column != "_source":
                parts.append(f"{column}: {value}")
        pages.append({"page": row_number, "text": ", ".join(parts), "method": "table"})
    return pages


def no_invoice_reason(result):
    # explain to the user why a readable file gave no invoices
    if result["kind"] == "pages":
        return "No invoice found: there is no invoice number in the text. Is this an invoice?"
    columns = []
    for row in result["rows"]:
        for column in row:
            if column != "_source" and column not in columns:
                columns.append(column)
    shown = ", ".join(str(c) for c in columns[:6])
    if len(columns) > 6:
        shown += ", ..."
    return f"No invoices found: no invoice-number column (columns: {shown}). Is this an invoice list?"


def invoices_already_in_database(except_document_id):
    # for the duplicate check
    stored = []
    for row in database.list_invoices():
        if row["document_id"] != except_document_id:
            values = {}
            for field in FIELDS:
                values[field] = row[field]
            stored.append(Invoice(**values))
    return stored


def process_document(document):
    document_id = document["id"]
    started = time.time()
    try:
        # 1. read
        result = read_file(Path(document["stored_path"]))
        if result["kind"] == "pages":
            pages = result["pages"]
        else:
            pages = table_rows_as_pages(result["rows"])

        # 2. save text + embeddings for search
        texts = []
        for page in pages:
            texts.append(page["text"])
        vectors = search.embed(texts)
        database.save_pages(document_id, pages, vectors)

        # 3. extract + validate
        already_seen = invoices_already_in_database(document_id)
        any_needs_review = False
        invoices = extract(result)
        for extracted in invoices:
            issues = validate(extracted["invoice"], already_seen)
            review = needs_review(issues)
            if review:
                any_needs_review = True
            database.save_invoice(document_id, extracted, issues, review)
            already_seen.append(extracted["invoice"])  # catch duplicates inside the same file too

        # 4. done
        note = None
        if len(invoices) == 0:
            # nothing that looks like an invoice - say why, instead of a silent "completed"
            any_needs_review = True
            note = no_invoice_reason(result)
        if any_needs_review:
            status = "needs_review"
        else:
            status = "completed"
        milliseconds = int((time.time() - started) * 1000)
        unit = "pages" if result["kind"] == "pages" else "rows"
        database.set_status(document_id, status, error=note, page_count=len(pages), processing_ms=milliseconds, unit=unit)
        print(f"[worker] {document['filename']}: {status} in {milliseconds} ms")

    except BadFile as error:
        # broken or fake file
        database.set_status(document_id, "failed", error=str(error))
        print(f"[worker] {document['filename']}: rejected - {error}")
    except Exception as error:
        # something else went wrong - log it, keep the worker alive
        database.set_status(document_id, "failed", error=f"Unexpected error: {error}")
        print(f"[worker] {document['filename']}: FAILED - {error}")


def worker_loop(stop_signal):
    while not stop_signal.is_set():
        document = database.take_next_queued_document()
        if document is None:
            time.sleep(1)  # nothing queued
        else:
            process_document(document)


stop_signal = threading.Event()
threads = []


def start_workers(how_many=2):
    global stop_signal
    # a new signal each time, so workers from an earlier start can't come back to life
    stop_signal = threading.Event()
    database.requeue_stuck_documents()
    for number in range(how_many):
        thread = threading.Thread(target=worker_loop, args=(stop_signal,), daemon=True, name=f"worker-{number}")
        thread.start()
        threads.append(thread)
    print(f"[worker] started {how_many} background workers")


def stop_workers():
    stop_signal.set()
    # wait for each worker to finish the file it is on, so nothing is left half-done
    for thread in threads:
        thread.join(timeout=60)
    threads.clear()
