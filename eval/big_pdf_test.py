# the brief says pdfs can be ~1000 pages. this glues the sample pdfs into one
# 1000-page file and times reading + extraction + validation.
# run: python eval/big_pdf_test.py            (digital pages, fast)
#      python eval/big_pdf_test.py --scanned  (scanned pages, needs ocr, slow)
import sys
import tempfile
import time
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from extractor import extract  # noqa: E402
from reader import read_file  # noqa: E402
from validator import validate  # noqa: E402

FILES = Path(__file__).resolve().parent / "dataset" / "files"
PAGES = 1000
scanned = "--scanned" in sys.argv
pattern = "scanned_*.pdf" if scanned else "digital_*.pdf"
pages_wanted = 100 if scanned else PAGES  # ocr is ~1 s a page, so only 100 for the scanned run

big = pymupdf.open()
sources = sorted(FILES.glob(pattern))
while big.page_count < pages_wanted:
    for source in sources:
        if big.page_count < pages_wanted:
            with pymupdf.open(source) as pdf:
                big.insert_pdf(pdf, to_page=0)

path = Path(tempfile.mkdtemp()) / "big.pdf"
big.save(path)
print(f"made {path} with {big.page_count} pages")

started = time.time()
result = read_file(path)
read_seconds = time.time() - started
invoices = extract(result)
for item in invoices:
    validate(item["invoice"])
total_seconds = time.time() - started

print(f"read: {read_seconds:.1f} s, total: {total_seconds:.1f} s, "
      f"{total_seconds / big.page_count * 1000:.1f} ms per page, {len(invoices)} invoices found")
