# tests for reader, extractor, validator. run: python -m pytest -v

import pytest


from extractor import (Invoice, LineItem, extract, extract_with_rules, remove_invented_values,
                       split_into_invoices, to_date, to_number)
from reader import BadFile, detect_type, read_file
from validator import needs_review, validate

SAMPLE_TEXT = """Acme Supplies Ltd
TAX INVOICE
Invoice No: INV-2025-00042
Invoice Date: 25/04/2025
Bill To:
City Hospital
Description   Qty   Unit Price   Amount
Gloves box   2   10.00   20.00
Masks pack   3   5.00   15.00
Subtotal: $35.00
Tax: $3.50
Total: $38.50
"""


# ---------- reader ----------

def test_fake_pdf_is_rejected(tmp_path):
    fake = tmp_path / "invoice.pdf"
    fake.write_text("this is not a pdf")
    with pytest.raises(BadFile):
        detect_type(fake)


def test_empty_file_is_rejected(tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_bytes(b"")
    with pytest.raises(BadFile):
        detect_type(empty)


def test_csv_with_title_row_is_read(tmp_path):
    csv_file = tmp_path / "ledger.csv"
    csv_file.write_text("My ledger,,\nInvoice No,Supplier,Total\nINV-1,Acme,100.00\n")
    result = read_file(csv_file)
    assert result["kind"] == "table"
    assert result["rows"][0]["Invoice No"] == "INV-1"


def test_digital_pdf_is_read_without_ocr(tmp_path):
    import pymupdf
    pdf_path = tmp_path / "invoice.pdf"
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((50, 72), SAMPLE_TEXT, fontsize=10)
    pdf.save(pdf_path)
    result = read_file(pdf_path)
    assert result["pages"][0]["method"] == "text"
    assert "INV-2025-00042" in result["pages"][0]["text"]


# ---------- extractor ----------

def test_to_number_handles_symbols_and_commas():
    assert to_number("$3,472.76") == 3472.76
    assert to_number("USD 13.69") == 13.69
    assert to_number("abc") is None


def test_to_date_handles_several_styles():
    assert to_date("25/04/2025") == "2025-04-25"
    assert to_date("05 Apr 2026") == "2026-04-05"
    assert to_date("not a date") is None


def test_rules_extract_all_fields():
    invoice = extract_with_rules(SAMPLE_TEXT)
    assert invoice.invoice_number == "INV-2025-00042"
    assert invoice.invoice_date == "2025-04-25"
    assert invoice.supplier_name == "Acme Supplies Ltd"
    assert invoice.customer_name == "City Hospital"
    assert (invoice.subtotal, invoice.tax, invoice.total) == (35.0, 3.5, 38.5)
    assert invoice.currency == "USD"
    assert len(invoice.line_items) == 2


def test_invented_values_are_removed():
    # fake values that are not in the text
    invoice = Invoice(invoice_number="INV-2025-00042", supplier_name="Made Up Corp", total=999.99)
    cleaned, removed = remove_invented_values(invoice, SAMPLE_TEXT)
    assert cleaned.invoice_number == "INV-2025-00042"  # this one is real, keep it
    assert cleaned.supplier_name is None and cleaned.total is None
    assert set(removed) == {"supplier_name", "total"}


def test_multi_invoice_pdf_is_split_and_continuation_pages_join():
    pages = [
        {"page": 1, "text": "Invoice No: INV-1\nTotal: 10.00", "method": "text"},
        {"page": 2, "text": "Invoice No: INV-1 (continued)\nmore lines", "method": "text"},
        {"page": 3, "text": "Invoice No: INV-2\nTotal: 20.00", "method": "text"},
    ]
    chunks = split_into_invoices(pages)
    assert [c["source"] for c in chunks] == ["pages 1-2", "page 3"]


def test_spreadsheet_rows_grouped_into_invoices():
    rows = [
        {"Invoice No": "INV-1", "Supplier": "Acme", "Total": "30", "Description": "A", "Amount": "10", "_source": "r2"},
        {"Invoice No": "INV-1", "Supplier": "Acme", "Total": "30", "Description": "B", "Amount": "20", "_source": "r3"},
        {"Invoice No": "INV-2", "Supplier": "Acme", "Total": "5", "_source": "r4"},
    ]
    results = extract({"kind": "table", "rows": rows})
    assert len(results) == 2
    assert len(results[0]["invoice"].line_items) == 2


# ---------- validator ----------

def good_invoice():
    return Invoice(invoice_number="INV-1", invoice_date="2025-01-10", supplier_name="Acme",
                   customer_name="Clinic", subtotal=35.0, tax=3.5, total=38.5, currency="USD",
                   line_items=[LineItem(description="Gloves", quantity=2, unit_price=10, amount=20),
                               LineItem(description="Masks", quantity=3, unit_price=5, amount=15)])


def codes(issues):
    return {issue["code"] for issue in issues}


def test_correct_invoice_has_no_issues():
    issues = validate(good_invoice())
    assert issues == []
    assert not needs_review(issues)


def test_wrong_total_is_caught():
    invoice = good_invoice()
    invoice.total = 40.0
    assert "TOTAL_MISMATCH" in codes(validate(invoice))


def test_wrong_line_item_is_caught():
    invoice = good_invoice()
    invoice.line_items[0].amount = 25.0  # should be 20
    assert "LINE_ITEM_MISMATCH" in codes(validate(invoice))


def test_missing_total_needs_review():
    invoice = good_invoice()
    invoice.total = None
    issues = validate(invoice)
    assert "MISSING_FIELD" in codes(issues)
    assert needs_review(issues)


def test_future_date_is_only_a_warning():
    invoice = good_invoice()
    invoice.invoice_date = "2999-01-01"
    issues = validate(invoice)
    assert "FUTURE_DATE" in codes(issues)
    assert not needs_review(issues)


def test_duplicate_is_caught():
    assert "DUPLICATE_INVOICE" in codes(validate(good_invoice(), already_seen=[good_invoice()]))


def test_rounding_tolerance():
    invoice = good_invoice()
    invoice.total = 38.51  # 1 cent off is fine
    assert "TOTAL_MISMATCH" not in codes(validate(invoice))
