#!/bin/bash
# Installs everything the app needs inside the codespace (runs once).
# No "set -e": if one step fails, the others still run, and the summary at the end says what's missing.
cd "$(dirname "$0")/.."

echo "== 1/4 Python packages =="
python -m pip install --no-cache-dir -r requirements.txt

echo "== 2/4 Tesseract OCR =="
# 'update' can fail because of an unrelated broken package source (e.g. yarn) - carry on anyway
sudo apt-get update -q || echo "(apt-get update had errors, trying the install anyway)"
sudo apt-get install -y -q tesseract-ocr

echo "== 3/4 Web page =="
(cd frontend && npm install && npm run build)

echo "== 4/4 Search model (about 130 MB, once) =="
(cd backend && python -c "import search; search.embed(['warm up'])")

echo "== Check =="
python -c "import uvicorn, fastapi, fitz" && echo "Python packages: OK" || echo "Python packages: MISSING"
command -v tesseract >/dev/null && echo "Tesseract: OK" || echo "Tesseract: MISSING (scans and photos won't be read)"
[ -f frontend/dist/index.html ] && echo "Web page: OK" || echo "Web page: MISSING"
