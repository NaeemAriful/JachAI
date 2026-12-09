#!/bin/bash
# Installs everything the app needs inside the codespace (runs once).
set -e

echo "== Installing Tesseract OCR =="
sudo apt-get update -q
sudo apt-get install -y -q tesseract-ocr

echo "== Installing Python packages =="
pip install --no-cache-dir -r requirements.txt

echo "== Building the web page =="
cd frontend
npm install
npm run build
cd ..

echo "== Downloading the search model (about 130 MB, once) =="
cd backend
python -c "import search; search.embed(['warm up'])"

echo "== Setup done =="
