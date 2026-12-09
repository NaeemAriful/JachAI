import re
from pathlib import Path

import pandas as pd
import pymupdf
import pytesseract
from PIL import Image

# use the portable tesseract if it's there (E:\AI_JOB\tools)
PORTABLE_TESSERACT = Path(__file__).resolve().parents[2] / "tools" / "Tesseract-OCR" / "tesseract.exe"
if PORTABLE_TESSERACT.exists():
    pytesseract.pytesseract.tesseract_cmd = str(PORTABLE_TESSERACT)

# less text than this on a pdf page = probably a scan
MIN_TEXT_CHARS = 30

# extension -> what the file should really be
EXTENSIONS = {
    ".pdf": "pdf",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".tif": "image",
    ".tiff": "image",
    ".xlsx": "xlsx",
    ".xls": "xls",
    ".csv": "csv",
}


class BadFile(Exception):
    pass


def detect_type(path: Path) -> str:
    data = path.read_bytes()
    start = data[:8]
    ext = path.suffix.lower()

    if len(data) == 0:
        raise BadFile("File is empty")

    # check the first bytes, not just the extension
    if start.startswith(b"%PDF"):
        real = "pdf"
    elif start.startswith(b"\x89PNG"):
        real = "image"
    elif start.startswith(b"\xff\xd8\xff"):  # jpg
        real = "image"
    elif start.startswith(b"II*\x00") or start.startswith(b"MM\x00*"):  # tiff
        real = "image"
    elif start.startswith(b"PK"):  # xlsx is actually a zip
        real = "xlsx"
    elif start.startswith(b"\xd0\xcf\x11\xe0"):  # old excel
        real = "xls"
    elif ext == ".csv" and b"\x00" not in data[:4096]:  # csv is just text
        real = "csv"
    else:
        raise BadFile(f"Unsupported or unrecognised file (extension {ext})")

    expected = EXTENSIONS.get(ext)  # ja ja paite pari file type
    if expected != real:
        raise BadFile(f"File content is {real} but the extension says {ext}")
    return real


def ocr(image: Image.Image) -> str:
    gray = image.convert("L")
    # psm 6 = read it as one block of text
    text = pytesseract.image_to_string(gray, config="--psm 6")
    return text.strip()


def read_pdf(path: Path) -> list[dict]:
    try:
        pdf = pymupdf.open(path)
    except Exception:
        raise BadFile("Corrupted or unreadable PDF")  # no details: they can contain server paths

    if pdf.needs_pass:
        raise BadFile("PDF is password protected")

    pages = []
    page_number = 0
    for page in pdf:  # one page at a time so big pdfs don't eat memory
        page_number += 1
        text = page.get_text().strip()

        if len(text) >= MIN_TEXT_CHARS:
            pages.append({"page": page_number, "text": text, "method": "text"})
        else:
            # scanned page -> turn it into an image and ocr it
            picture = page.get_pixmap(dpi=300)
            image = Image.frombytes("RGB", (picture.width, picture.height), picture.samples)
            pages.append({"page": page_number, "text": ocr(image), "method": "ocr"})

    pdf.close()
    return pages


def read_image(path: Path) -> list[dict]:
    try:
        image = Image.open(path)
        image.load()
    except Exception:
        raise BadFile("Corrupted or unreadable image")

    # tiff files can have more than one page
    frame_count = getattr(image, "n_frames", 1)

    pages = []
    for i in range(frame_count):
        image.seek(i)
        pages.append({"page": i + 1, "text": ocr(image), "method": "ocr"})
    return pages


def find_header_row(df):
    # sometimes there's a title above the table, so the header is the first row
    # with at least 3 filled cells and no numbers in it (titles have 1 cell, data rows have numbers)
    for index, row in df.iterrows():
        filled = 0
        has_number = False
        for cell in row:
            if pd.notna(cell) and str(cell).strip():
                filled += 1
                if re.fullmatch(r"[\d.,\s$%-]+", str(cell).strip()):
                    has_number = True
        if filled >= 3 and not has_number:
            return index
    return None


def read_spreadsheet(path: Path, kind: str) -> list[dict]:
    try:
        if kind == "csv":
            # sep=None -> pandas figures out if it's , or ;
            df = pd.read_csv(path, sep=None, engine="python", header=None, dtype=str)
            sheets = {"csv": df}
        else:
            sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=str, engine="calamine")
    except Exception:
        raise BadFile("Corrupted or unreadable spreadsheet")

    rows = []
    for sheet_name, df in sheets.items():
        df = df.dropna(how="all")

        header_index = find_header_row(df)
        if header_index is None:
            continue

        headers = []
        for h in df.loc[header_index]:
            headers.append(str(h).strip())

        # everything below the header row is data
        data_rows = df.loc[header_index:].iloc[1:]
        for index, row in data_rows.iterrows():
            record = {}
            for header, value in zip(headers, row):
                if pd.notna(value):
                    record[header] = str(value).strip()
            record["_source"] = f"{sheet_name} row {index + 1}"
            rows.append(record)

    if not rows:
        raise BadFile("No invoice table found in the spreadsheet")
    return rows


def read_file(path: Path) -> dict:
    kind = detect_type(path)

    if kind == "pdf":
        pages = read_pdf(path)
    elif kind == "image":
        pages = read_image(path)
    else:
        rows = read_spreadsheet(path, kind)
        return {"kind": "table", "rows": rows}

    has_text = False
    for p in pages:
        if p["text"]:
            has_text = True
    if not has_text:
        raise BadFile("No readable text found (blank or unreadable scan)")

    return {"kind": "pages", "pages": pages}


# quick test: python reader.py some_file.pdf
if __name__ == "__main__":
    import sys
    result = read_file(Path(sys.argv[1]))
    if result["kind"] == "table":
        for row in result["rows"][:5]:
            print(row)
        print(f"... {len(result['rows'])} rows")
    else:
        for p in result["pages"]:
            print(f"----- page {p['page']} ({p['method']}) -----")
            print(p["text"])
