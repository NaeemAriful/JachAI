"""Generate a labeled evaluation dataset of invoices in every supported format.

Output: eval/dataset/files/*  +  eval/dataset/labels.json

Coverage
  * digital PDFs (two different layouts, several currencies / date formats)
  * a long multi-invoice PDF (many invoices, some spanning 2 pages)
  * scanned PDFs (pages rasterised, rotated, noised, blurred, saved image-only)
  * PNG / JPG / multi-page TIFF, clean and degraded (low-res, JPEG artefacts, skew)
  * XLSX ledger (2 sheets incl. a title block), XLS ledger, CSV ledger (; delimited too)
  * injected errors: wrong totals, wrong line-item maths, duplicates, missing fields
  * cross-verification pairs: the same invoice in a PDF and in the Excel ledger,
    some with deliberately different totals/dates
  * corrupted / invalid files: truncated PDF, random bytes as .png, empty CSV, fake .pdf

The data is synthetic (no real company data), generated with a fixed seed so results are
reproducible. Usage:  python eval/generate_dataset.py [--n 60]
"""
from __future__ import annotations

import argparse
import io
import json
import random
import shutil
from datetime import date, timedelta
from pathlib import Path

import pymupdf as fitz
import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

OUT = Path(__file__).parent / "dataset"
FILES = OUT / "files"
rng = random.Random(42)

SUPPLIERS = ["Acme Industrial Supplies Ltd", "Northwind Traders Inc", "Bengal Office Solutions",
             "Globex Logistics GmbH", "Initech Software LLC", "Sunrise Medical Equipment",
             "Delta Packaging Co", "Blue River Consulting", "Pioneer Electronics Ltd", "Green Leaf Foods"]
CUSTOMERS = ["Care Guide Health Services", "Cottage Home Care", "Metro General Hospital", "Riverside Clinic",
             "Lakeside Pharmacy", "City Care Center", "Harbor Nursing Home", "Hilltop Diagnostics"]
PRODUCTS = [("Nitrile gloves (box of 100)", 8, 15), ("Surgical masks (pack 50)", 5, 12), ("Printer paper A4 ream", 4, 7),
            ("Wheelchair standard", 120, 260), ("Blood pressure monitor", 25, 60), ("Consulting hours", 40, 120),
            ("Delivery charge", 10, 40), ("Thermometer digital", 6, 18), ("Hand sanitizer 500ml", 3, 8),
            ("Laptop docking station", 90, 180), ("Cloud backup subscription", 15, 60), ("Bandage roll", 1, 4),
            ("Oxygen cylinder refill", 30, 75), ("Office chair ergonomic", 80, 220)]
CURRENCIES = [("USD", "$"), ("EUR", "€"), ("GBP", "£"), ("BDT", "Tk"), ("USD", "USD ")]
DATE_STYLES = ["%Y-%m-%d", "%d/%m/%Y", "%B %d, %Y", "%d %b %Y", "%m/%d/%Y"]


def money(v: float) -> str:
    return f"{v:,.2f}"


def make_invoice(i: int, *, n_items=None, error: str | None = None) -> dict:
    d = date(2025, 1, 1) + timedelta(days=rng.randint(0, 600))
    cur, sym = rng.choice(CURRENCIES)
    items = []
    for _ in range(n_items or rng.randint(1, 6)):
        name, lo, hi = rng.choice(PRODUCTS)
        q = rng.randint(1, 20)
        p = round(rng.uniform(lo, hi), 2)
        items.append({"description": name, "quantity": q, "unit_price": p, "amount": round(q * p, 2)})
    subtotal = round(sum(x["amount"] for x in items), 2)
    rate = rng.choice([0.0, 0.05, 0.075, 0.1, 0.15, 0.2])
    tax = round(subtotal * rate, 2)
    total = round(subtotal + tax, 2)
    inv = {"invoice_number": f"INV-{2025 + i % 2}-{1000 + i:05d}", "invoice_date": d.isoformat(),
           "supplier_name": rng.choice(SUPPLIERS), "customer_name": rng.choice(CUSTOMERS),
           "subtotal": subtotal, "tax": tax, "total": total, "currency": cur, "line_items": items,
           "_sym": sym, "_date_fmt": rng.choice(DATE_STYLES), "expected_errors": []}
    if error == "total_mismatch":
        inv["total"] = round(total + rng.choice([10, 25.5, 100]), 2)
        inv["expected_errors"] = ["TOTAL_MISMATCH"]
    elif error == "line_mismatch":
        inv["line_items"][0]["amount"] = round(inv["line_items"][0]["amount"] + 5, 2)
        inv["subtotal"] = round(sum(x["amount"] for x in inv["line_items"]), 2)
        inv["total"] = round(inv["subtotal"] + inv["tax"], 2)
        inv["expected_errors"] = ["LINE_ITEM_MISMATCH"]
    elif error == "missing_number":
        inv["invoice_number"] = None
        inv["expected_errors"] = ["MISSING_FIELD"]
    return inv


def text_lines(inv: dict, layout: int) -> list[str]:
    sym = inv["_sym"]
    ds = date.fromisoformat(inv["invoice_date"]).strftime(inv["_date_fmt"])
    if layout == 2:  # "unseen" layout: no standard labels, prose-style items, supplier in the footer
        lines = ["STATEMENT OF CHARGES", f"Ref. {inv['invoice_number']}  |  issued {date.fromisoformat(inv['invoice_date']).strftime('%d %B %Y')}",
                 f"Prepared for {inv['customer_name']}", "", "Charges:"]
        for it in inv["line_items"]:
            lines.append(f"  {it['quantity']} x {it['description']} @ {money(it['unit_price'])} = {money(it['amount'])}")
        lines += ["", f"Net {money(inv['subtotal'])}  |  Levy {money(inv['tax'])}  |  Amount payable {inv['currency']} {money(inv['total'])}",
                  "", f"Please remit to {inv['supplier_name']}, Account 0042-118, within 14 days."]
        return lines
    if layout == 0:
        lines = [inv["supplier_name"], "123 Commerce Road, Dhaka", "", "TAX INVOICE",
                 f"Invoice No: {inv['invoice_number']}" if inv["invoice_number"] else "",
                 f"Invoice Date: {ds}", "", "Bill To:", inv["customer_name"], "", "Description   Qty   Unit Price   Amount"]
    else:
        lines = ["INVOICE", f"From: {inv['supplier_name']}", f"Customer: {inv['customer_name']}",
                 f"Invoice # {inv['invoice_number']}" if inv["invoice_number"] else "", f"Date: {ds}",
                 f"Currency: {inv['currency']}", "", "Item   Qty   Price   Total"]
    for it in inv["line_items"]:
        lines.append(f"{it['description']}   {it['quantity']}   {money(it['unit_price'])}   {money(it['amount'])}")
    lines += ["", f"Subtotal: {sym}{money(inv['subtotal'])}",
              f"Tax: {sym}{money(inv['tax'])}" if layout == 0 else f"VAT: {sym}{money(inv['tax'])}",
              f"Total: {sym}{money(inv['total'])}" if layout == 0 else f"Total Due: {sym}{money(inv['total'])}",
              "", "Thank you for your business. Payment due within 30 days."]
    return lines


def draw_pdf_pages(c: canvas.Canvas, inv: dict, layout: int, two_pages=False):
    lines = text_lines(inv, layout)
    if two_pages:  # split items onto a second page, header repeated with the same number
        cut = lines.index("") + 1 if "" in lines else 4
        cut = max(cut, len(lines) // 2)
        chunks = [lines[:cut], [f"Invoice No: {inv['invoice_number']} (continued)"] + lines[cut:]]
    else:
        chunks = [lines]
    for chunk in chunks:
        y = 800
        for ln in chunk:
            c.setFont("Helvetica-Bold" if ln in ("TAX INVOICE", "INVOICE") else "Helvetica", 11)
            c.drawString(50, y, ln)
            y -= 18
        c.showPage()


def pdf_bytes(invs: list[dict], two_page_idx=(), offset: int = 0) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for k, inv in enumerate(invs):
        draw_pdf_pages(c, inv, (k + offset) % 2, two_pages=k in two_page_idx)
    c.save()
    return buf.getvalue()


def _font(size=28):
    for f in ("arial.ttf", "DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_image(inv: dict, layout: int, quality: str) -> Image.Image:
    W, H = 1700, 2200
    img = Image.new("L", (W, H), 255)
    dr = ImageDraw.Draw(img)
    f = _font(30)
    y = 120
    for ln in text_lines(inv, layout):
        dr.text((110, y), ln.replace("€", "EUR ").replace("£", "GBP "), fill=0, font=f)
        y += 48
    if quality == "degraded":
        img = img.rotate(rng.uniform(-2.5, 2.5), expand=True, fillcolor=255)
        arr = np.array(img).astype(np.int16)
        arr += np.random.default_rng(rng.randint(0, 999)).normal(0, 28, arr.shape).astype(np.int16)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(1.1))
        img = img.resize((img.width * 2 // 3, img.height * 2 // 3))
    return img


def label(inv: dict, source_ref: str | None = None) -> dict:
    out = {k: v for k, v in inv.items() if not k.startswith("_")}
    # symbols rendered as currency codes in images: the label is the ISO code either way
    if source_ref:
        out["source_ref"] = source_ref
    return out


def main(n: int):
    if OUT.exists():
        shutil.rmtree(OUT)
    FILES.mkdir(parents=True)
    labels: dict[str, dict] = {}
    counter = iter(range(1, 10_000))

    def nxt(**kw):
        return make_invoice(next(counter), **kw)

    errors = ["total_mismatch", "line_mismatch", "missing_number"]

    # 1. digital single-invoice PDFs
    ledger_pairs = []
    for k in range(n // 3):
        inv = nxt(error=errors[k % 3] if k % 7 == 3 else None)
        name = f"digital_{k:03d}.pdf"
        (FILES / name).write_bytes(pdf_bytes([inv], offset=k))
        labels[name] = {"kind": "pdf_digital", "invoices": [label(inv)]}
        if k < 8 and inv["invoice_number"]:
            ledger_pairs.append(inv)

    # 1b. unseen-layout PDFs: labels the rule-based extractor was not written for
    for k in range(8):
        inv = nxt()
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        draw_pdf_pages(c, inv, 2)
        c.save()
        name = f"unseen_layout_{k:03d}.pdf"
        (FILES / name).write_bytes(buf.getvalue())
        labels[name] = {"kind": "pdf_unseen_layout", "invoices": [label(inv)]}

    # 2. multi-invoice PDF (long document)
    multi = [nxt() for _ in range(25)]
    multi[3]["expected_errors"] = ["DUPLICATE_INVOICE"]
    multi.append(dict(multi[3]))  # duplicate inside the batch
    (FILES / "batch_multi_invoice.pdf").write_bytes(pdf_bytes(multi, two_page_idx={2, 7, 11, 19}))
    labels["batch_multi_invoice.pdf"] = {"kind": "pdf_multi", "invoices": [label(i) for i in multi]}

    # 3. scanned PDFs (image-only pages)
    for k in range(n // 6):
        inv = nxt()
        img = render_image(inv, k % 2, "degraded" if k % 2 else "clean")
        b = io.BytesIO()
        img.convert("RGB").save(b, "JPEG", quality=70)
        doc = fitz.open()
        page = doc.new_page(width=595, height=842)
        page.insert_image(page.rect, stream=b.getvalue())
        name = f"scanned_{k:03d}.pdf"
        doc.save(FILES / name)
        labels[name] = {"kind": "pdf_scanned_" + ("degraded" if k % 2 else "clean"), "invoices": [label(inv)]}

    # 4. images
    for k in range(n // 4):
        inv = nxt()
        quality = "degraded" if k % 3 == 2 else "clean"
        img = render_image(inv, k % 2, quality)
        ext = [".png", ".jpg", ".tiff"][k % 3]
        name = f"image_{k:03d}{ext}"
        if ext == ".jpg":
            img.convert("RGB").save(FILES / name, quality=60 if quality == "degraded" else 90)
        else:
            img.save(FILES / name)
        labels[name] = {"kind": f"image_{quality}", "invoices": [label(inv)]}
    # multi-page TIFF with two invoices
    a, b_ = nxt(), nxt()
    fr = [render_image(a, 0, "clean"), render_image(b_, 1, "clean")]
    fr[0].save(FILES / "image_multipage.tiff", save_all=True, append_images=fr[1:])
    labels["image_multipage.tiff"] = {"kind": "image_multipage", "invoices": [label(a), label(b_)]}

    # 5. spreadsheets (ledger style) - include cross-verification copies of PDF invoices
    ledger = [nxt() for _ in range(12)]
    cross = []
    for j, inv in enumerate(ledger_pairs):
        copy = json.loads(json.dumps(inv))
        if j % 3 == 1:   # deliberate mismatch vs the PDF
            copy["total"] = round(copy["total"] + 50, 2)
            copy["expected_errors"] = ["TOTAL_MISMATCH"] if copy["subtotal"] is not None else []
            copy["_cross_mismatch"] = ["total"]
        cross.append(copy)

    def rows_for(invs, with_items: bool):
        rows = []
        for inv in invs:
            base = {"Invoice No": inv["invoice_number"], "Invoice Date": inv["invoice_date"],
                    "Supplier": inv["supplier_name"], "Customer": inv["customer_name"],
                    "Subtotal": inv["subtotal"], "Tax": inv["tax"], "Total": inv["total"], "Currency": inv["currency"]}
            if with_items:
                for it in inv["line_items"]:
                    rows.append({**base, "Description": it["description"], "Qty": it["quantity"],
                                 "Unit Price": it["unit_price"], "Amount": it["amount"]})
            else:
                rows.append(base)
        return pd.DataFrame(rows)

    xlsx = FILES / "ledger_2025.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        df1 = rows_for(ledger[:6] + cross, with_items=True)
        title = pd.DataFrame([["Accounts Payable Ledger - FY2025"] + [""] * (len(df1.columns) - 1), [""] * len(df1.columns)],
                             columns=df1.columns)
        hdr = pd.DataFrame([df1.columns.tolist()], columns=df1.columns)
        pd.concat([title, hdr, df1.astype(object)]).to_excel(w, sheet_name="Q1", index=False, header=False)
        rows_for(ledger[6:9], with_items=False).to_excel(w, sheet_name="Q2", index=False)
    labels[xlsx.name] = {"kind": "xlsx", "invoices": [label(i) for i in ledger[:6] + cross] +
                         [dict(label(i), line_items=[]) for i in ledger[6:9]],
                         "cross_mismatches": {c["invoice_number"]: c["_cross_mismatch"] for c in cross if "_cross_mismatch" in c}}
    try:
        import xlwt  # noqa: F401
        from pandas.io.excel import ExcelWriter  # noqa: F401
        wb = xlwt.Workbook()
        sh = wb.add_sheet("Ledger")
        df = rows_for(ledger[9:11], with_items=False)
        for j, col in enumerate(df.columns):
            sh.write(0, j, col)
        for r, row in enumerate(df.itertuples(index=False), 1):
            for j, v in enumerate(row):
                sh.write(r, j, v)
        wb.save(str(FILES / "ledger_legacy.xls"))
        labels["ledger_legacy.xls"] = {"kind": "xls", "invoices": [dict(label(i), line_items=[]) for i in ledger[9:11]]}
    except ImportError:
        print("xlwt not installed - skipping .xls sample")
    df = rows_for([ledger[11]], with_items=True)
    df.to_csv(FILES / "ledger_export.csv", index=False)
    labels["ledger_export.csv"] = {"kind": "csv", "invoices": [label(ledger[11])]}
    semi = nxt()
    rows_for([semi], with_items=False).to_csv(FILES / "ledger_semicolon.csv", index=False, sep=";")
    labels["ledger_semicolon.csv"] = {"kind": "csv", "invoices": [dict(label(semi), line_items=[])]}

    # 6. corrupted / invalid files (expected to fail cleanly)
    good = pdf_bytes([nxt()])
    (FILES / "corrupt_truncated.pdf").write_bytes(good[: len(good) // 3])
    (FILES / "corrupt_random.png").write_bytes(bytes(rng.getrandbits(8) for _ in range(4000)))
    (FILES / "corrupt_empty.csv").write_bytes(b"")
    (FILES / "corrupt_fake.pdf").write_bytes(b"MZ\x90\x00 this is not a pdf" * 20)
    for name in ("corrupt_truncated.pdf", "corrupt_random.png", "corrupt_empty.csv", "corrupt_fake.pdf"):
        labels[name] = {"kind": "corrupt", "expect_failure": True, "invoices": []}

    (OUT / "labels.json").write_text(json.dumps(labels, indent=2, default=str))
    n_inv = sum(len(v["invoices"]) for v in labels.values())
    print(f"wrote {len(labels)} files, {n_inv} labeled invoices -> {OUT}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=60)
    main(ap.parse_args().n)
