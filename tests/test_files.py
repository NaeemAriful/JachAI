# tests on the real sample files in eval/dataset: ocr, excel, csv, broken files
import json
from pathlib import Path

import pytest


import extractor
from extractor import Invoice, extract
from reader import BadFile, read_file

FILES = Path(__file__).resolve().parents[1] / "eval" / "dataset" / "files"
LABELS = json.loads((FILES.parent / "labels.json").read_text())


def expected_numbers(name):
    return [invoice["invoice_number"] for invoice in LABELS[name]["invoices"]]


def found_numbers(name):
    return [result["invoice"].invoice_number for result in extract(read_file(FILES / name))]


# ---------- ocr ----------

def test_ocr_reads_a_png_photo():
    result = read_file(FILES / "image_000.png")
    assert result["pages"][0]["method"] == "ocr"
    invoice = extract(result)[0]["invoice"]
    assert invoice.invoice_number == "INV-2025-01064"
    assert invoice.total == 200.35


def test_ocr_reads_a_scanned_pdf():
    result = read_file(FILES / "scanned_000.pdf")
    assert result["pages"][0]["method"] == "ocr"  # no text layer -> ocr
    assert found_numbers("scanned_000.pdf") == expected_numbers("scanned_000.pdf")


def test_ocr_reads_every_page_of_a_tiff():
    result = read_file(FILES / "image_multipage.tiff")
    assert len(result["pages"]) == 2
    assert found_numbers("image_multipage.tiff") == expected_numbers("image_multipage.tiff")


def test_ocr_handles_a_poor_quality_scan():
    # image_002.tiff is blurred, a little rotated and noisy
    assert LABELS["image_002.tiff"]["kind"] == "image_degraded"
    assert found_numbers("image_002.tiff") == expected_numbers("image_002.tiff")


# ---------- spreadsheets ----------

def test_xlsx_with_two_sheets_is_read():
    rows = read_file(FILES / "ledger_2025.xlsx")["rows"]
    sheets = {row["_source"].split(" row ")[0] for row in rows}
    assert sheets == {"Q1", "Q2"}
    assert set(expected_numbers("ledger_2025.xlsx")) <= set(found_numbers("ledger_2025.xlsx"))


def test_old_xls_is_read():
    assert set(expected_numbers("ledger_legacy.xls")) <= set(found_numbers("ledger_legacy.xls"))


def test_semicolon_csv_is_read():
    assert set(expected_numbers("ledger_semicolon.csv")) <= set(found_numbers("ledger_semicolon.csv"))


# ---------- multi-page pdf with several invoices ----------

def test_pdf_with_many_invoices_is_split():
    assert found_numbers("batch_multi_invoice.pdf") == expected_numbers("batch_multi_invoice.pdf")


# ---------- broken files ----------

@pytest.mark.parametrize("name", ["corrupt_fake.pdf", "corrupt_truncated.pdf", "corrupt_random.png",
                                  "corrupt_empty.csv"])
def test_corrupt_files_are_rejected(name):
    with pytest.raises(BadFile):
        read_file(FILES / name)


def test_wrong_extension_is_rejected(tmp_path):
    # a real png renamed to .pdf
    renamed = tmp_path / "invoice.pdf"
    renamed.write_bytes((FILES / "image_000.png").read_bytes())
    with pytest.raises(BadFile, match="extension"):
        read_file(renamed)


def test_blank_scan_is_rejected(tmp_path):
    from PIL import Image
    blank = tmp_path / "blank.png"
    Image.new("RGB", (400, 300), "white").save(blank)
    with pytest.raises(BadFile, match="No readable text"):
        read_file(blank)


# ---------- the gemini path (the real api is replaced by a fake, so no cost) ----------

# rules can't find a customer here -> gemini should be asked
TEXT = "Acme Supplies Ltd\nInvoice No: INV-7\nDate: 01/02/2025\nTotal: $50.00\n"


def fake_gemini(monkeypatch, answer):
    calls = []

    def fake(text):
        calls.append(text)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(extractor, "ai_is_available", lambda: True)
    monkeypatch.setattr(extractor, "extract_with_gemini", fake)
    return calls


def one_page(text):
    return {"kind": "pages", "pages": [{"page": 1, "text": text, "method": "text"}]}


def test_gemini_is_asked_when_rules_miss_fields(monkeypatch):
    calls = fake_gemini(monkeypatch, Invoice(invoice_number="INV-7", supplier_name="Acme Supplies Ltd", total=50.0))
    result = extract(one_page(TEXT))[0]
    assert len(calls) == 1
    assert result["method"] == "gemini"
    assert result["invoice"].total == 50.0


def test_gemini_is_not_asked_when_rules_are_enough(monkeypatch):
    from test_pipeline import SAMPLE_TEXT  # rules read every field of this one
    calls = fake_gemini(monkeypatch, Invoice())
    result = extract(one_page(SAMPLE_TEXT))[0]
    assert calls == []  # no api call, no cost
    assert result["method"] == "rules"


def test_gemini_cannot_invent_values(monkeypatch):
    # the model "hallucinates" a customer and a tax that are not in the text
    fake_gemini(monkeypatch, Invoice(invoice_number="INV-7", customer_name="Ghost Clinic", tax=4.55))
    invoice = extract(one_page(TEXT))[0]["invoice"]
    assert invoice.invoice_number == "INV-7"
    assert invoice.customer_name is None and invoice.tax is None


def test_rules_result_is_kept_when_gemini_fails(monkeypatch):
    fake_gemini(monkeypatch, RuntimeError("no internet"))
    result = extract(one_page(TEXT))[0]
    assert result["method"] == "rules"
    assert result["invoice"].invoice_number == "INV-7"


# ---------- spreadsheets with unfamiliar column names ----------

def make_xlsx(path, rows):
    from openpyxl import Workbook
    book = Workbook()
    for row in rows:
        book.active.append(row)
    book.save(path)


def test_other_common_column_names_work_without_ai(tmp_path):
    path = tmp_path / "bills.xlsx"
    make_xlsx(path, [
        ["Purchase bills - March"],  # title row above the table
        ["Bill No.", "Bill Date", "Seller", "Buyer", "Sub-Total", "VAT", "Amount Due", "Ccy"],
        ["B-501", "2025-03-04", "Delta Pharma", "City Clinic", "200.00", "30.00", "230.00", "BDT"],
    ])
    invoice = extract(read_file(path))[0]["invoice"]
    assert invoice.invoice_number == "B-501"
    assert invoice.supplier_name == "Delta Pharma"
    assert (invoice.subtotal, invoice.tax, invoice.total) == (200.0, 30.0, 230.0)
    assert invoice.currency == "BDT"


def test_gemini_maps_unknown_columns(tmp_path, monkeypatch):
    path = tmp_path / "weird.xlsx"
    make_xlsx(path, [
        ["Doc Ref", "Party", "Payable"],
        ["Z-9", "Acme Ltd", "75.50"],
    ])
    calls = []

    def fake_mapping(instructions, text, answer_shape):
        calls.append(text)
        # "Made Up" is not a real header -> must be ignored
        return answer_shape(invoice_number="Doc Ref", supplier_name="Party", total="Payable", tax="Made Up")
    monkeypatch.setattr(extractor, "ai_is_available", lambda: True)
    monkeypatch.setattr(extractor, "ask_gemini", fake_mapping)

    result = extract(read_file(path))[0]
    assert len(calls) == 1  # one call for the whole sheet, not one per row
    assert result["method"] == "spreadsheet + gemini columns"
    assert (result["invoice"].invoice_number, result["invoice"].total) == ("Z-9", 75.5)
    assert result["invoice"].tax is None


def test_unknown_columns_without_ai_give_no_invoices(tmp_path):
    path = tmp_path / "weird.xlsx"
    make_xlsx(path, [["Doc Ref", "Party", "Payable"], ["Z-9", "Acme Ltd", "75.50"]])
    assert extract(read_file(path)) == []  # nothing guessed


# text as OCR reads a modern two-column invoice: no colons, and the right column
# ("Invoice date", "Due date") is glued onto the left column's lines
MODERN_LAYOUT = """ee ry 1200 Market St, Suite 400
Northwind Studio cae inmoorocoaced Invoice # INV-1042
BILL TO DETAILS
Accounts Payable Invoice date Dec 1, 2026
sorrese a Due date Dec 31, 2026
Brand strategy workshop 1 $1,800.00 $1,800.00
Image retouching 20 $15.00 $300.00
Bank transfer (ACH), credit card, check Subtotal $3,750.00
Notes Tax rate 8.5%
Thank you for your business. Tax $302.81
Total $3,865.31
Balance due $3,865.31
"""


def test_rules_read_a_two_column_layout_without_colons():
    invoice = extractor.extract_with_rules(MODERN_LAYOUT)
    assert invoice.invoice_number == "INV-1042"
    assert invoice.invoice_date == "2026-12-01"  # not the due date
    assert invoice.customer_name == "Accounts Payable"  # right column cut off
    assert invoice.supplier_name is None  # OCR junk on the first line is not a name
    assert (invoice.subtotal, invoice.tax, invoice.total) == (3750.0, 302.81, 3865.31)  # "8.5%" is not the tax
    assert len(invoice.line_items) == 2
