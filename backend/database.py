# tables:
#   documents  - one row per uploaded file
#   pages      - text of each page (for search)
#   invoices   - invoices found in a file
#   issues     - problems found in an invoice
#   history    - what happened to each file and when (upload, status changes, fixes)
#   pages_fts  - search index on pages.text
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "jachai.db"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def rows_to_dicts(rows):
    result = []
    for row in rows:
        result.append(dict(row))
    return result


def new_id():
    return uuid.uuid4().hex[:12]  # random id like 3f9a1c0b7d2e


# ---------- opening the database ----------
# new connection every time, because the api and the workers run in different threads

def get_connection():
    connection = sqlite3.connect(DB_PATH, timeout=30)
    connection.row_factory = sqlite3.Row  # so i can do row["filename"]
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def create_tables():
    connection = get_connection()
    # WAL = reading and writing at the same time is ok
    connection.execute("PRAGMA journal_mode = WAL")
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS documents (
            id            TEXT PRIMARY KEY,
            filename      TEXT NOT NULL,
            stored_path   TEXT NOT NULL,
            status        TEXT NOT NULL,       -- queued / processing / completed / needs_review / failed
            error         TEXT,                -- why it failed, if it failed
            page_count    INTEGER,
            processing_ms INTEGER,             -- how long processing took
            created_at    TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS pages (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            page        INTEGER NOT NULL,
            method      TEXT,                  -- text / ocr / table
            text        TEXT NOT NULL,
            embedding   TEXT                   -- json list of numbers
        );

        CREATE TABLE IF NOT EXISTS invoices (
            id             TEXT PRIMARY KEY,
            document_id    TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            source         TEXT,               -- where in the file: "page 3", "Q1 row 7"
            method         TEXT,               -- rules / gemini / spreadsheet
            invoice_number TEXT,
            invoice_date   TEXT,
            supplier_name  TEXT,
            customer_name  TEXT,
            subtotal       REAL,
            tax            REAL,
            total          REAL,
            currency       TEXT,
            line_items     TEXT,               -- json
            needs_review   INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS issues (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id TEXT NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
            code       TEXT NOT NULL,          -- e.g. TOTAL_MISMATCH
            severity   TEXT NOT NULL,          -- error / warning
            message    TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS history (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            event       TEXT NOT NULL,         -- uploaded / processing / completed / failed / corrected ...
            details     TEXT,                  -- error message, or what was changed
            created_at  TEXT NOT NULL
        );

        -- faster filtering
        CREATE INDEX IF NOT EXISTS idx_invoices_number   ON invoices(invoice_number);
        CREATE INDEX IF NOT EXISTS idx_invoices_supplier ON invoices(supplier_name);
        CREATE INDEX IF NOT EXISTS idx_documents_status  ON documents(status);

        -- search index. rowid = pages.id
        CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(text);
    """)
    connection.commit()
    connection.close()


# ---------- documents ----------

def add_document(filename, stored_path):
    document_id = new_id()
    connection = get_connection()
    connection.execute(
        "INSERT INTO documents (id, filename, stored_path, status, created_at) VALUES (?, ?, ?, 'queued', ?)",
        (document_id, filename, str(stored_path), now()),
    )
    # always use ? (never f-strings in sql) -> no sql injection
    # history in the same commit: otherwise a worker could log "processing" before "uploaded"
    connection.execute("INSERT INTO history (document_id, event, details, created_at) VALUES (?, ?, ?, ?)",
                       (document_id, "uploaded", filename, now()))
    connection.commit()
    connection.close()
    return document_id


def set_status(document_id, status, error=None, page_count=None, processing_ms=None, unit="pages"):
    connection = get_connection()
    connection.execute(
        "UPDATE documents SET status = ?, error = ?, page_count = ?, processing_ms = ? WHERE id = ?",
        (status, error, page_count, processing_ms, document_id),
    )
    connection.commit()
    connection.close()
    details = error
    if processing_ms is not None:
        details = f"{page_count} {unit} in {processing_ms} ms"  # rows for spreadsheets
        if error:
            details += f" - {error}"
    add_history(document_id, status, details)


def take_next_queued_document():
    # grab the oldest queued file and mark it in one go, so two workers never get the same one
    connection = get_connection()
    row = connection.execute("""
        UPDATE documents SET status = 'processing'
        WHERE id = (SELECT id FROM documents WHERE status = 'queued' ORDER BY created_at LIMIT 1)
        RETURNING *
    """).fetchone()
    connection.commit()
    connection.close()
    if row is None:
        return None
    add_history(row["id"], "processing")
    return dict(row)


def requeue_stuck_documents():
    # if the app crashed mid-way, put those files back in the queue
    connection = get_connection()
    connection.execute("UPDATE documents SET status = 'queued' WHERE status = 'processing'")
    connection.commit()
    connection.close()


def list_documents():
    connection = get_connection()
    rows = connection.execute("""
        SELECT documents.*,
               (SELECT COUNT(*) FROM invoices WHERE invoices.document_id = documents.id) AS invoice_count
        FROM documents ORDER BY created_at DESC
    """).fetchall()
    connection.close()
    return rows_to_dicts(rows)


def get_document(document_id):
    connection = get_connection()
    row = connection.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
    connection.close()
    if row is None:
        return None
    return dict(row)


def clear_results(document_id):
    # used by reprocess
    connection = get_connection()
    connection.execute("DELETE FROM pages_fts WHERE rowid IN (SELECT id FROM pages WHERE document_id = ?)",
                       (document_id,))
    connection.execute("DELETE FROM pages WHERE document_id = ?", (document_id,))
    connection.execute("DELETE FROM invoices WHERE document_id = ?", (document_id,))
    connection.execute("UPDATE documents SET status = 'queued', error = NULL WHERE id = ?", (document_id,))
    connection.commit()
    connection.close()
    add_history(document_id, "reprocess requested")


def delete_document(document_id):
    connection = get_connection()
    connection.execute("DELETE FROM pages_fts WHERE rowid IN (SELECT id FROM pages WHERE document_id = ?)",
                       (document_id,))
    connection.execute("DELETE FROM documents WHERE id = ?", (document_id,))  # cascade removes the rest
    connection.commit()
    connection.close()


# ---------- processing history ----------

def add_history(document_id, event, details=None):
    connection = get_connection()
    connection.execute("INSERT INTO history (document_id, event, details, created_at) VALUES (?, ?, ?, ?)",
                       (document_id, event, details, now()))
    connection.commit()
    connection.close()


def get_history(document_id):
    connection = get_connection()
    rows = connection.execute("SELECT event, details, created_at FROM history WHERE document_id = ? ORDER BY id",
                              (document_id,)).fetchall()
    connection.close()
    return rows_to_dicts(rows)


# ---------- pages (the text, for search) ----------

def save_pages(document_id, pages, embeddings):
    connection = get_connection()
    for page, vector in zip(pages, embeddings):
        if vector is None:
            vector_json = None
        else:
            vector_json = json.dumps(vector)
        cursor = connection.execute(
            "INSERT INTO pages (document_id, page, method, text, embedding) VALUES (?, ?, ?, ?, ?)",
            (document_id, page["page"], page["method"], page["text"], vector_json),
        )
        # same text into the search index
        connection.execute("INSERT INTO pages_fts (rowid, text) VALUES (?, ?)", (cursor.lastrowid, page["text"]))
    connection.commit()
    connection.close()


def get_pages(document_id):
    connection = get_connection()
    rows = connection.execute("SELECT page, method, text FROM pages WHERE document_id = ? ORDER BY page",
                              (document_id,)).fetchall()
    connection.close()
    return rows_to_dicts(rows)


# ---------- invoices and their issues ----------

def save_invoice(document_id, result, issues, review):
    invoice = result["invoice"]
    invoice_id = new_id()

    items = []
    for item in invoice.line_items:
        items.append(item.model_dump())
    connection = get_connection()
    connection.execute("""
        INSERT INTO invoices (id, document_id, source, method, invoice_number, invoice_date, supplier_name,
                              customer_name, subtotal, tax, total, currency, line_items, needs_review)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (invoice_id, document_id, result["source"], result["method"], invoice.invoice_number,
          invoice.invoice_date, invoice.supplier_name, invoice.customer_name, invoice.subtotal, invoice.tax,
          invoice.total, invoice.currency, json.dumps(items), int(review)))
    for issue in issues:
        connection.execute("INSERT INTO issues (invoice_id, code, severity, message) VALUES (?, ?, ?, ?)",
                           (invoice_id, issue["code"], issue["severity"], issue["message"]))
    connection.commit()
    connection.close()
    return invoice_id


def row_to_invoice_dict(connection, row):
    invoice = dict(row)
    invoice["line_items"] = json.loads(invoice["line_items"] or "[]")
    invoice["needs_review"] = bool(invoice["needs_review"])
    issue_rows = connection.execute("SELECT code, severity, message FROM issues WHERE invoice_id = ?",
                                    (invoice["id"],)).fetchall()
    invoice["issues"] = rows_to_dicts(issue_rows)
    return invoice


def list_invoices(supplier=None, invoice_number=None, needs_review=None, document_id=None,
                  min_total=None, max_total=None):
    # only add the filters that were given
    conditions = []
    values = []
    if supplier:
        conditions.append("invoices.supplier_name LIKE ?")
        values.append(f"%{supplier}%")  # partial match
    if invoice_number:
        conditions.append("invoices.invoice_number = ?")
        values.append(invoice_number)
    if needs_review is not None:
        conditions.append("invoices.needs_review = ?")
        values.append(int(needs_review))
    if document_id:
        conditions.append("invoices.document_id = ?")
        values.append(document_id)
    if min_total is not None:
        conditions.append("invoices.total >= ?")
        values.append(min_total)
    if max_total is not None:
        conditions.append("invoices.total <= ?")
        values.append(max_total)

    sql = "SELECT invoices.*, documents.filename FROM invoices JOIN documents ON documents.id = invoices.document_id"
    if conditions:
        sql = sql + " WHERE " + " AND ".join(conditions)
    sql = sql + " ORDER BY invoices.invoice_date DESC"

    connection = get_connection()
    rows = connection.execute(sql, values).fetchall()
    invoices = []
    for row in rows:
        invoices.append(row_to_invoice_dict(connection, row))
    connection.close()
    return invoices


def get_invoice(invoice_id):
    connection = get_connection()
    row = connection.execute("SELECT invoices.*, documents.filename FROM invoices "
                             "JOIN documents ON documents.id = invoices.document_id WHERE invoices.id = ?",
                             (invoice_id,)).fetchone()
    invoice = None
    if row is not None:
        invoice = row_to_invoice_dict(connection, row)
    connection.close()
    return invoice


def update_invoice(invoice_id, changes):
    # only these columns can be changed
    allowed = ["invoice_number", "invoice_date", "supplier_name", "customer_name",
               "subtotal", "tax", "total", "currency"]
    connection = get_connection()
    for field, value in changes.items():
        if field in allowed:
            connection.execute(f"UPDATE invoices SET {field} = ? WHERE id = ?", (value, invoice_id))
    connection.commit()
    connection.close()


def replace_issues(invoice_id, issues, review):
    connection = get_connection()
    connection.execute("DELETE FROM issues WHERE invoice_id = ?", (invoice_id,))
    for issue in issues:
        connection.execute("INSERT INTO issues (invoice_id, code, severity, message) VALUES (?, ?, ?, ?)",
                           (invoice_id, issue["code"], issue["severity"], issue["message"]))
    connection.execute("UPDATE invoices SET needs_review = ? WHERE id = ?", (int(review), invoice_id))
    connection.commit()
    connection.close()


# ---------- cross-verification: the same invoice seen in two different files ----------
# same invoice number in more than one file -> do they agree?

def cross_verify():
    connection = get_connection()
    numbers = connection.execute("""
        SELECT invoice_number FROM invoices
        WHERE invoice_number IS NOT NULL
        GROUP BY invoice_number
        HAVING COUNT(DISTINCT document_id) > 1
    """).fetchall()

    report = []
    for row in numbers:
        number = row["invoice_number"]
        rows = connection.execute("""
            SELECT documents.filename, invoices.source, invoices.supplier_name, invoices.invoice_date,
                   invoices.subtotal, invoices.tax, invoices.total, invoices.currency
            FROM invoices JOIN documents ON documents.id = invoices.document_id
            WHERE invoices.invoice_number = ?
        """, (number,)).fetchall()
        copies = rows_to_dicts(rows)

        differences = []
        for field in ["supplier_name", "invoice_date", "subtotal", "tax", "total", "currency"]:
            values = set()
            for copy in copies:
                if copy[field] is not None:
                    values.add(copy[field])
            if len(values) > 1:  # files disagree
                differences.append(field)

        report.append({"invoice_number": number, "copies": copies,
                       "differences": differences, "consistent": len(differences) == 0})
    connection.close()
    return report


# ---------- dashboard numbers ----------

def stats():
    connection = get_connection()
    by_status = {}
    for row in connection.execute("SELECT status, COUNT(*) AS n FROM documents GROUP BY status"):
        by_status[row["status"]] = row["n"]
    issue_counts = {}
    for row in connection.execute("SELECT code, COUNT(*) AS n FROM issues WHERE severity = 'error' GROUP BY code"):
        issue_counts[row["code"]] = row["n"]
    result = {
        "documents": sum(by_status.values()),
        "by_status": by_status,
        "invoices": connection.execute("SELECT COUNT(*) FROM invoices").fetchone()[0],
        "needs_review": connection.execute("SELECT COUNT(*) FROM invoices WHERE needs_review = 1").fetchone()[0],
        "errors_by_code": issue_counts,
        "avg_processing_ms": connection.execute("SELECT AVG(processing_ms) FROM documents").fetchone()[0],
    }
    connection.close()
    return result
