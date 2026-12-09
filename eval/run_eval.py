# runs every file in eval/dataset through the pipeline and compares with labels.json
# writes eval/REPORT.md.  run: python eval/run_eval.py
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from extractor import FIELDS, GEMINI_MODEL, ai_is_available, extract   # noqa: E402
from reader import BadFile, read_file                          # noqa: E402
from validator import validate                                 # noqa: E402

DATASET = ROOT / "eval" / "dataset"
labels = json.loads((DATASET / "labels.json").read_text())


def same_value(expected, got):
    # numbers: within 1 cent. text: ignore case
    if expected is None or got is None:
        return expected == got
    if isinstance(expected, (int, float)):
        return abs(float(expected) - float(got)) < 0.01
    return str(expected).strip().lower() == str(got).strip().lower()


def pair_up(expected_invoices, extracted):
    # match expected and extracted invoices by invoice number
    by_number = {r["invoice"].invoice_number: r["invoice"] for r in extracted}
    if len(expected_invoices) == 1 and len(extracted) == 1:
        return [(expected_invoices[0], extracted[0]["invoice"])]
    return [(e, by_number.get(e["invoice_number"])) for e in expected_invoices]


# counters
times = []
files_ok = files_bad_rejected = files_bad_total = files_valid_total = 0
invoices_total = invoices_found = 0
fields_total = fields_correct = 0
per_kind = {}  # kind -> [correct, total]
errors_planted = errors_caught = 0
missed = []
already_seen = []  # for the duplicate check
methods = {}  # rules / gemini / spreadsheet -> how many invoices

for filename, label in labels.items():
    path = DATASET / "files" / filename
    is_corrupt = filename.startswith("corrupt")
    started = time.time()
    try:
        extracted = extract(read_file(path))
    except BadFile:
        if is_corrupt:
            files_bad_rejected += 1
        files_bad_total += is_corrupt
        continue
    times.append(time.time() - started)
    if is_corrupt:
        files_bad_total += 1  # corrupt file got through
        continue
    files_valid_total += 1
    files_ok += 1
    for result in extracted:
        methods[result["method"]] = methods.get(result["method"], 0) + 1

    # --- extraction accuracy
    for expected, got in pair_up(label["invoices"], extracted):
        invoices_total += 1
        if got is not None:
            invoices_found += 1
        counts = per_kind.setdefault(label["kind"], [0, 0])
        for field in FIELDS:
            correct = got is not None and same_value(expected.get(field), getattr(got, field))
            fields_total += 1
            fields_correct += correct
            counts[0] += correct
            counts[1] += 1

    # --- validation: did we catch the errors that were planted on purpose?
    found_codes = {}
    for result in extracted:
        issues = validate(result["invoice"], already_seen)
        already_seen.append(result["invoice"])
        codes = {i["code"] for i in issues if i["severity"] == "error"}
        found_codes.setdefault(result["invoice"].invoice_number, set()).update(codes)
    for expected in label["invoices"]:
        for code in expected.get("expected_errors", []):
            errors_planted += 1
            codes_for_this = found_codes.get(expected["invoice_number"], set())
            if expected["invoice_number"] is None:
                codes_for_this = set().union(*found_codes.values())
            if code in codes_for_this:
                errors_caught += 1
            else:
                missed.append(f"{filename} {expected['invoice_number']} {code}")


def percent(a, b):
    return f"{100 * a / b:.1f}%" if b else "n/a"


times.sort()
p95 = times[int(len(times) * 0.95) - 1] if times else 0
mode = f"regex rules, then {GEMINI_MODEL} when rules miss fields" if ai_is_available() else "regex rules only (no API key)"

report = f"""# Evaluation report

Extraction mode: **{mode}**
Dataset: {len(labels)} synthetic files (`eval/dataset`, made by `eval/generate_dataset.py`), {invoices_total} labelled invoices.

## Summary

| Metric | Result |
|---|---|
| Valid files processed without error | {files_ok} / {files_valid_total} ({percent(files_ok, files_valid_total)}) |
| Corrupt files correctly rejected | {files_bad_rejected} / {files_bad_total} ({percent(files_bad_rejected, files_bad_total)}) |
| Invoices found | {invoices_found} / {invoices_total} ({percent(invoices_found, invoices_total)}) |
| **Field accuracy** (8 fields per invoice) | **{fields_correct} / {fields_total} ({percent(fields_correct, fields_total)})** |
| Planted errors caught by validation | {errors_caught} / {errors_planted} ({percent(errors_caught, errors_planted)}) |
| Average time per file | {sum(times) / len(times):.2f} s |
| 95th percentile time per file | {p95:.2f} s |
| Invoices extracted by | {', '.join(f'{m}: {n}' for m, n in sorted(methods.items()))} |

## Field accuracy by kind of file

| Kind | Accuracy |
|---|---|
""" + "\n".join(f"| {kind} | {percent(c, t)} |" for kind, (c, t) in sorted(per_kind.items())) + f"""

## Missed validation errors

{chr(10).join('- ' + m for m in missed) or 'None'}

## How to read this

- Field accuracy counts a field as correct only if it exactly matches the label
  (numbers within 1 cent). An empty field counts as wrong, never as right.
- `pdf_unseen_layout` uses a layout the regex rules were never written for. That is where an LLM
  is expected to help most; run again with `GEMINI_API_KEY` set to compare.
- Validation is also expected to flag some invoices that have no planted error: the Excel ledger
  repeats invoices that also arrive as PDFs, and they are correctly reported as duplicates.
"""

(ROOT / "eval" / "REPORT.md").write_text(report, encoding="utf-8")
print(report)
