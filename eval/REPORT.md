# Evaluation report

Extraction mode: **regex rules, then gemini-3.5-flash-lite when rules miss fields**
Dataset: 63 synthetic files (`eval/dataset`, made by `eval/generate_dataset.py`), 102 labelled invoices.

## Summary

| Metric | Result |
|---|---|
| Valid files processed without error | 59 / 59 (100.0%) |
| Corrupt files correctly rejected | 4 / 4 (100.0%) |
| Invoices found | 102 / 102 (100.0%) |
| **Field accuracy** (8 fields per invoice) | **812 / 816 (99.5%)** |
| Planted errors caught by validation | 9 / 9 (100.0%) |
| Average time per file | 3.95 s |
| 95th percentile time per file | 15.50 s |
| Invoices extracted by | gemini: 9, rules: 72, spreadsheet: 21 |

## Field accuracy by kind of file

| Kind | Accuracy |
|---|---|
| csv | 100.0% |
| image_clean | 100.0% |
| image_degraded | 97.5% |
| image_multipage | 100.0% |
| pdf_digital | 98.8% |
| pdf_multi | 99.5% |
| pdf_scanned_clean | 100.0% |
| pdf_scanned_degraded | 100.0% |
| pdf_unseen_layout | 100.0% |
| xls | 100.0% |
| xlsx | 100.0% |

## Missed validation errors

None

## How to read this

- Field accuracy counts a field as correct only if it exactly matches the label
  (numbers within 1 cent). An empty field counts as wrong, never as right.
- `pdf_unseen_layout` uses a layout the regex rules were never written for. That is where an LLM
  is expected to help most; run again with `GEMINI_API_KEY` set to compare.
- Validation is also expected to flag some invoices that have no planted error: the Excel ledger
  repeats invoices that also arrive as PDFs, and they are correctly reported as duplicates.
