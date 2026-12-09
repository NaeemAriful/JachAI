from datetime import date, datetime


# floats are never exact (0.1 + 0.2 = 0.30000000000000004) so allow 2 cents difference
TOLERANCE = 0.02


def amounts_match(a, b):
    difference = abs(a - b)
    return difference <= TOLERANCE


def make_issue(code, severity, message):
    return {"code": code, "severity": severity, "message": message}


# ---------- missing fields ----------

def check_missing_fields(invoice):
    issues = []

    # can't pay an invoice without these -> error
    required_fields = ["invoice_number", "supplier_name", "total"]
    for field in required_fields:
        value = getattr(invoice, field)
        if value is None or value == "":
            issues.append(make_issue("MISSING_FIELD", "error", f"Required field '{field}' is missing"))

    # nice to have, can be fixed later -> just a warning
    recommended_fields = ["invoice_date", "customer_name", "currency"]
    for field in recommended_fields:
        value = getattr(invoice, field)
        if value is None or value == "":
            issues.append(make_issue("MISSING_FIELD", "warning", f"Field '{field}' is missing"))

    return issues


# ---------- subtotal + tax = total ----------

def check_total(invoice):
    issues = []

    if invoice.subtotal is None or invoice.tax is None or invoice.total is None:
        return issues

    expected_total = round(invoice.subtotal + invoice.tax, 2)
    if not amounts_match(expected_total, invoice.total):
        message = (f"subtotal {invoice.subtotal:.2f} + tax {invoice.tax:.2f} = {expected_total:.2f}, "
                   f"but total is {invoice.total:.2f}")
        issues.append(make_issue("TOTAL_MISMATCH", "error", message))

    return issues


# ---------- each line item:  quantity x unit price = amount ----------

def check_line_items(invoice):
    issues = []
    line_number = 0

    for item in invoice.line_items:
        line_number = line_number + 1

        # can't check if a number is missing
        if item.quantity is None or item.unit_price is None or item.amount is None:
            continue

        expected_amount = round(item.quantity * item.unit_price, 2)
        if not amounts_match(expected_amount, item.amount):
            message = (f"Line {line_number} '{item.description}': {item.quantity} x {item.unit_price} "
                       f"= {expected_amount:.2f}, but amount is {item.amount:.2f}")
            issues.append(make_issue("LINE_ITEM_MISMATCH", "error", message))

    return issues


# ---------- all line amounts added together = subtotal ----------

def check_line_items_sum(invoice):
    issues = []

    amounts = []
    for item in invoice.line_items:
        if item.amount is not None:
            amounts.append(item.amount)

    if len(amounts) == 0 or invoice.subtotal is None:
        return issues

    lines_total = round(sum(amounts), 2)
    if not amounts_match(lines_total, invoice.subtotal):
        message = f"Line items add up to {lines_total:.2f}, but subtotal is {invoice.subtotal:.2f}"
        issues.append(make_issue("LINE_ITEMS_SUM_MISMATCH", "error", message))

    return issues


# ---------- the date ----------

def check_date(invoice):
    issues = []

    if invoice.invoice_date is None:
        return issues

    try:
        invoice_day = datetime.strptime(invoice.invoice_date, "%Y-%m-%d").date()
    except ValueError:
        issues.append(make_issue("INVALID_DATE", "error", f"'{invoice.invoice_date}' is not a valid date"))
        return issues

    if invoice_day > date.today():
        issues.append(make_issue("FUTURE_DATE", "warning", f"Invoice date {invoice_day} is in the future"))

    return issues


# ---------- negative amounts ----------

def check_negative_amounts(invoice):
    issues = []

    for field in ["subtotal", "tax", "total"]:
        value = getattr(invoice, field)
        if value is not None and value < 0:
            # could be a credit note, so only a warning
            issues.append(make_issue("NEGATIVE_AMOUNT", "warning", f"{field} is negative ({value}) - credit note?"))

    return issues


# ---------- duplicates ----------
# same number + same supplier = probably the same bill sent twice

def check_duplicate(invoice, already_seen):
    issues = []

    if invoice.invoice_number is None:
        return issues

    for other in already_seen:
        same_number = other.invoice_number == invoice.invoice_number
        same_supplier = (other.supplier_name or "").lower() == (invoice.supplier_name or "").lower()
        if same_number and same_supplier:
            message = f"Invoice {invoice.invoice_number} from {invoice.supplier_name} was already received"
            issues.append(make_issue("DUPLICATE_INVOICE", "error", message))
            break

    return issues


# ---------- main functions ----------

def validate(invoice, already_seen=None):
    # empty list = no problems
    if already_seen is None:
        already_seen = []

    issues = []
    issues = issues + check_missing_fields(invoice)
    issues = issues + check_total(invoice)
    issues = issues + check_line_items(invoice)
    issues = issues + check_line_items_sum(invoice)
    issues = issues + check_date(invoice)
    issues = issues + check_negative_amounts(invoice)
    issues = issues + check_duplicate(invoice, already_seen)
    return issues


def needs_review(issues):
    for issue in issues:
        if issue["severity"] == "error":
            return True
    return False


# quick test: python validator.py some_invoice.pdf
if __name__ == "__main__":
    import sys
    from pathlib import Path
    from reader import read_file
    from extractor import extract

    seen = []
    for result in extract(read_file(Path(sys.argv[1]))):
        invoice = result["invoice"]
        issues = validate(invoice, seen)
        seen.append(invoice)

        print(f"\n--- {result['source']}: invoice {invoice.invoice_number}, total {invoice.total} ---")
        if not issues:
            print("  OK - all checks passed")
        for issue in issues:
            print(f"  {issue['severity'].upper():8} {issue['code']}: {issue['message']}")
        if needs_review(issues):
            print("  -> needs human review")
        else:
            print("  -> can be accepted")
