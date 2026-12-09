# JachAI One (যাচাই): AI Document Intelligence for Invoices

*"Jachai" (যাচাই) is Bangla for "verify": the app reads invoices and checks them before anyone pays.*

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/NaeemAriful/JachAI?quickstart=1)

**Try it without installing anything:** click the button above (you need a GitHub account). GitHub builds a
cloud computer with everything installed; the first start takes about 5 minutes, then the app opens in a new tab.

Upload invoices in any format (digital or scanned PDF, photos, Excel, CSV). The system reads them,
extracts the invoice data (regex rules first, Google Gemini when the rules miss fields), checks it for mistakes, stores it,
and lets you search, review and cross-check it in a web page.

Submission for the Care Guide **AI Engineer Intern** assessment.

| Assessment deliverable | Where |
|---|---|
| Source code | `backend/` (Python, FastAPI), `frontend/` (React) |
| Setup instructions | this README |
| Architecture diagram + database schema | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Working API + frontend | `start.ps1` → http://127.0.0.1:8001 (API docs at `/docs`) |
| PDF, image, Excel, CSV pipelines | `backend/reader.py` (+ `extractor.py` for spreadsheets) |
| Tests + test results | `tests/` (run `pytest`), results in [docs/test-results.txt](docs/test-results.txt) |
| Evaluation report with measured metrics | [eval/REPORT.md](eval/REPORT.md) |
| AI prompts + AI-assistance disclosure | [docs/AI_DISCLOSURE.md](docs/AI_DISCLOSURE.md) |
| Walkthrough video | *link here* |

![Architecture](docs/architecture.svg)

## What each file does

| Task | File | In one sentence |
|---|---|---|
| 1. Document processing | `backend/reader.py` | Detects the real file type from its first bytes, reads PDF text, OCRs scans and images, reads spreadsheets. |
| 2. AI extraction | `backend/extractor.py` | Splits multi-invoice PDFs, tries regex rules first, asks Gemini only if fields are missing, deletes any value not found in the text. |
| 3. Validation | `backend/validator.py` | Seven checks: missing fields, totals, line items, line sum, date, negative amounts, duplicates. |
| 4. API + background processing | `backend/main.py`, `backend/worker.py` | Upload answers at once; worker threads process queued files from the database. |
| 5. Database + search | `backend/database.py`, `backend/search.py` | SQLite tables (incl. processing history), keyword search (FTS5), semantic search (embeddings), cross-verification. |
| 6. Frontend | `frontend/src/App.jsx` | Tabs: Documents, Review (correct + re-check), Search, Cross-check, Dashboard. |
| 7. Tests + evaluation | `tests/`, `eval/run_eval.py`, `eval/big_pdf_test.py` | 48 automated tests; accuracy measured on 63 labelled files; 1000-page PDF timing. |

## Results (measured on 63 labelled files / 102 invoices)

| Metric | Rules only (no key) | Rules + Gemini |
|---|---|---|
| Valid files processed | 59 / 59 (100%) | 59 / 59 (100%) |
| Corrupt files rejected with a clear message | 4 / 4 (100%) | 4 / 4 (100%) |
| **Field accuracy** (8 fields × 102 invoices) | **93.6%** | **99.5%** |
| Field accuracy on a layout the rules were never written for | 25% | **100%** |
| Planted errors caught by validation | 9 / 9 | 9 / 9 |
| Invoices sent to Gemini | 0 | 9 of 102 (the rest: rules 72, spreadsheet 21) |
| Average time per file | 0.15 s | 4.7 s |
| One Gemini call (free tier, `gemini-3.5-flash-lite`) | – | 9–37 s |

Gemini fixed the layout the rules couldn't read, while 91% of invoices never needed it (no cost, no delay).
The extra time only affects those few files, and it happens in the background worker, not while the user waits.

| Speed test | Result |
|---|---|
| 1000-page digital PDF (read + extract + validate) | 1.1 s (about 1 ms per page) |
| Scanned PDF with OCR | about 0.45 s per page (100 pages in 45 s) |

Full reports: [eval/REPORT.md](eval/REPORT.md) (rules + Gemini), [eval/REPORT_rules.md](eval/REPORT_rules.md) (rules only).

## Setup (Windows)

You need **Python 3.12**, **Node.js 20+** and **Tesseract OCR**
(installed, or the portable copy in `..\tools\Tesseract-OCR`).

```powershell
cd JachAI
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
cd frontend; npm install; npm run build; cd ..
```

Optional, to use Gemini: get a free key at https://aistudio.google.com/apikey, copy `.env.example` to `.env`
and put the key after `GEMINI_API_KEY=`. Without a key everything still works, with the regex rules only.

### How extraction decides between rules and Gemini

| Step | What happens | Cost |
|---|---|---|
| 1 | Regex rules read the invoice | free, instant |
| 2 | If invoice number, date, supplier, customer or total is still empty → ask Gemini (`gemini-3.5-flash-lite`) | free tier |
| 3 | Any value (from either) that is not in the document text is deleted | free |
| 4 | Validation checks the numbers; doubtful invoices go to human review | free |

Spreadsheets: columns are matched by name first, from a list of common names per field
(e.g. total = "Total", "Grand Total", "Amount Due", ...). Only if the invoice number or total column
is still not found, Gemini gets the **header row** (plus one example row) once per sheet and says which
column is which. Headers Gemini names that don't exist are ignored, and the numbers always come
straight from the cells, so AI can't invent amounts. Try `samples/ledger_unusual_columns.xlsx`
(columns like "Doc Ref", "Party", "Payable"; the third row has a wrong total on purpose).
Every invoice records which method produced it (`rules`, `gemini`, `spreadsheet`).

Privacy note: on Gemini's free tier, Google may use the data to improve its products. For real
financial documents, use the paid tier (or keep rules-only mode, which sends nothing anywhere).

## Run in GitHub Codespaces (no install)

Codespaces is a free cloud computer from GitHub. The app runs there, in your browser, so you don't
need to install anything and your own PC can be off. You only need a GitHub account.

**First time (about 5 minutes):**

1. Open this repo on GitHub and click **Open in GitHub Codespaces** at the top of this page
   (or the green **<> Code** button → **Codespaces** tab → **Create codespace on main**).
2. A VS Code editor opens in the browser. The setup (`.devcontainer/setup.sh`) installs
   Python packages, Tesseract OCR, the web page and the search model. It ends with a check:
   ```
   Python packages: OK
   Tesseract: OK
   Web page: OK
   ```
3. The server starts by itself (`.devcontainer/start.sh`). Wait for
   `Uvicorn running on http://0.0.0.0:8001`.
4. Open the app: click **Open in Browser** on the pop-up, or open the **PORTS** tab
   (next to TERMINAL) and click the globe icon next to port **8001**.
   The address looks like `https://<name>-8001.app.github.dev`.

**Start the app by hand** (after reopening a stopped codespace, or if it isn't running).
In the TERMINAL:

```bash
bash .devcontainer/start.sh
```

If setup didn't finish, this script runs it first, then starts the server. Stop the server with `Ctrl+C`.

**Try it with test files:** in the file list on the left, open `eval/dataset/files` or `samples`,
right-click a file → **Download**, then drag it onto the upload box in the app.

**Use Gemini (optional):** without a key the app runs on the regex rules only. To add one, go to
GitHub → **Settings → Codespaces → Secrets**, add `GEMINI_API_KEY`, allow it for this repo, then restart
the codespace. Never put the key in a file in the repo.

**Get the latest code** into an existing codespace:

```bash
git pull
bash .devcontainer/start.sh
```

**When you're done:** go to https://github.com/codespaces → **...** next to the codespace →
**Stop** (keep it) or **Delete**. It also stops by itself after 30 minutes without use.
Reopening a stopped codespace takes seconds; uploaded files are kept until you delete it.

**If something goes wrong:**

| What you see | What to do |
|---|---|
| `No module named uvicorn` | Setup didn't finish. Run `bash .devcontainer/start.sh` (it finishes the setup). |
| No tab opens | **PORTS** tab → globe icon next to 8001. |
| Port 8001 not listed | The server isn't running: run `bash .devcontainer/start.sh`. |
| `Tesseract: MISSING` | Run `sudo apt-get install -y tesseract-ocr`. Without it, scans and photos can't be read. |
| `address already in use` | The server is already running in another terminal; just open port 8001. |

## Run (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

(`-ExecutionPolicy Bypass` lets this one script run even if Windows blocks scripts by default; it changes no system setting.)

Open http://127.0.0.1:8001 for the web page, or http://127.0.0.1:8001/docs to try the API.
Test files are in `eval/dataset/files` and `samples/`. Drag them onto the upload area.

You can also try each step on its own from the `backend` folder:

```powershell
python reader.py    ..\eval\dataset\files\scanned_000.pdf   # step 1: the text
python extractor.py ..\eval\dataset\files\digital_001.pdf   # step 2: the invoice JSON
python validator.py ..\eval\dataset\files\digital_003.pdf   # step 3: the checks
```

## Tests and evaluation

```powershell
.venv\Scripts\python -m pytest -v            # 48 tests
.venv\Scripts\python eval\run_eval.py        # writes eval\REPORT.md
.venv\Scripts\python eval\big_pdf_test.py    # times a 1000-page PDF (add --scanned for OCR)
.venv\Scripts\python eval\generate_dataset.py   # re-create the test files (optional)
```

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Status and AI mode |
| GET | `/api/stats` | Dashboard numbers |
| POST | `/api/documents` | Upload one or more files (202, processed in background) |
| GET | `/api/documents` | All files with status |
| GET | `/api/documents/{id}` | One file: pages text, invoices and processing history |
| GET | `/api/documents/{id}/file` | Download the original |
| POST | `/api/documents/{id}/reprocess` | Process again |
| DELETE | `/api/documents/{id}` | Delete file and results |
| GET | `/api/invoices` | Filters: `supplier`, `invoice_number`, `needs_review`, `min_total`, `max_total` |
| GET / PATCH | `/api/invoices/{id}` | Read / correct an invoice (checks re-run, change logged in history) |
| GET | `/api/search?q=&mode=keyword\|semantic\|hybrid` | Search |
| GET | `/api/cross-verify` | Same invoice in several files, and where they differ |

## Known limitations

See the end of [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). In short: rules mode is weak on new layouts,
OCR can damage an invoice number, ambiguous dates are read day-first, and there is no login (local demo).
