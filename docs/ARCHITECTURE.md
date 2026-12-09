# Architecture

## Architecture diagram

![Architecture](architecture.svg)

To edit it, open `architecture.svg` itself in draw.io (app.diagrams.net or the VS Code "Draw.io Integration" extension): the diagram is stored inside the image.

Same picture as a Mermaid chart (GitHub draws it):

```mermaid
flowchart LR
    UI["React UI<br/>App.jsx"] -- "HTTP /api/..." --> API["FastAPI<br/>main.py"]
    API -- "status = queued" --> DB[("SQLite<br/>jachai.db")]
    API -- reads --> DB
    W["Background workers<br/>worker.py"] -- "take next queued" --> DB
    W --> R["reader.py<br/>PDF text / OCR / spreadsheets"]
    R --> X["extractor.py<br/>split + extract + remove invented values"]
    X -- "1. always first" --> RU["Regex rules"]
    X -- "2. only if rules miss fields + key set" --> C["Gemini API<br/>gemini-3.5-flash-lite"]
    X --> V["validator.py<br/>7 checks"]
    R --> S["search.py<br/>embeddings (local model)"]
    V -- "invoices + issues" --> DB
    S -- "pages + vectors" --> DB
    T["Tesseract OCR"] --- R
```

## How one file flows through the system

```
 Browser (React, frontend/src/App.jsx)
    │  POST /api/documents  (one or many files)
    ▼
 main.py ─────── saves the file under a random name, checks its first bytes,
    │            inserts a row in `documents` with status = queued, answers 202 at once
    ▼
 worker.py ───── background threads take the oldest queued document from the database
    │
    ├─► reader.py      Task 1   file → text
    │                  PDF text layer │ OCR (Tesseract) for scanned pages and images │ pandas for Excel/CSV
    │
    ├─► search.py      Task 5   each page → embedding vector (fastembed, runs locally)
    │
    ├─► extractor.py   Task 2   text → Invoice JSON
    │                  split multi-invoice PDFs │ regex rules, then Gemini if fields missing │
    │                  remove any value that does not appear in the text
    │
    ├─► validator.py   Task 3   7 checks → issues (error / warning) → needs_review yes/no
    │
    └─► database.py    Task 5   save pages, invoices, issues; status = completed / needs_review / failed
                                                    │
 Browser tabs read it back through the API ◄────────┘
   Documents │ Review (PATCH corrections, re-validate) │ Search │ Cross-check │ Dashboard
```

## Database schema (SQLite, `data/jachai.db`)

```
documents                         pages                              pages_fts (FTS5 index)
─────────                         ─────                              ─────────
id            TEXT PK  ◄───────── document_id  TEXT FK               rowid = pages.id
filename      TEXT                id           INTEGER PK ─────────► text
stored_path   TEXT                page         INTEGER
status        TEXT                method       TEXT (text/ocr/table)
error         TEXT                text         TEXT
page_count    INTEGER             embedding    TEXT (JSON vector)
processing_ms INTEGER
created_at    TEXT
      ▲
      │                           issues
invoices                          ──────
────────                          id          INTEGER PK
id             TEXT PK ◄───────── invoice_id  TEXT FK
document_id    TEXT FK            code        TEXT  (TOTAL_MISMATCH, ...)
source         TEXT               severity    TEXT  (error / warning)
method         TEXT               message     TEXT
invoice_number TEXT (indexed)
invoice_date   TEXT
supplier_name  TEXT (indexed)
customer_name  TEXT
subtotal, tax, total  REAL
currency       TEXT
line_items     TEXT (JSON list)
needs_review   INTEGER (0/1)

history  (processing history: one row per event)
───────
id           INTEGER PK
document_id  TEXT FK → documents.id
event        TEXT  (uploaded / processing / completed / needs_review / failed / reprocess requested / corrected)
details      TEXT  (error message, "3 pages in 450 ms", or "total: 60.0 -> 55.0")
created_at   TEXT
```

Deleting a document deletes its pages, invoices, issues and history (`ON DELETE CASCADE`).

## Design decisions (and why)

| Decision | Why | Trade-off / what I would change at scale |
|---|---|---|
| Upload returns 202, work happens in a background worker | OCR of a long scan takes minutes; an HTTP request cannot wait that long | — |
| The queue is the `documents` table | Survives crashes and restarts; no extra service (Redis, Celery) to install | For many servers: a real queue (Redis/RQ, Celery, SQS) |
| One atomic `UPDATE ... RETURNING` to take a job | Two workers can never take the same file | — |
| Check file type by its first bytes, not the extension | A renamed or corrupt file is rejected with a clear message | — |
| OCR only pages without a text layer | Text layer is exact and instant; OCR is slow and can misread | — |
| Rules first, Gemini only when the rules miss fields | Known layouts cost nothing and are instant; Gemini (JSON schema output) handles layouts never seen before | Needs internet for new layouts; free tier has rate limits and Google may use free-tier data |
| Regex rules as fallback | Works offline and without a key; app never stops | Only knows layouts it was written for (25% on the unseen layout) |
| Delete any extracted value not found in the text | Guarantees "never invent values", even if the AI hallucinates | May drop a value the AI reformatted unusually |
| Spreadsheets mapped by column name; Gemini only maps the header row when the names are unknown | One cheap call per sheet instead of per row; cell values never pass through the AI, so amounts can't be invented | Needs a key for very unusual headers; without one those rows are skipped, not guessed |
| SQLite + FTS5 + embeddings stored as JSON | One file, zero setup, easy to inspect | Millions of pages: PostgreSQL + pgvector or a vector DB |
| Validation flags, never auto-fixes | A human decides about money | — |

## Limits I know about

- Rules mode is weak on unseen layouts; that is what the Gemini path is for.
- If the rules fill every important field but read one wrongly, Gemini is not asked; validation is the safety net there.
- OCR can break an invoice number with a space (`INV-2026-01 075`); validation / review catches it.
- Ambiguous dates like `04/10/2025` are read day-first; cross-verification shows when another source disagrees.
- In one PDF holding many invoices, a page with no invoice number is treated as the next page of the
  invoice before it (that is how continuation pages work). The 1000-page test found 950 of 1000 invoices
  because one sample deliberately has no number; validation still flags that invoice for review.
- Semantic search compares the query with every page; fine for thousands of pages, not millions.
- No user accounts or authentication: this is a local demo.
