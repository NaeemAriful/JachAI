# starts JachAI One on http://127.0.0.1:8001 (builds the page first if needed)
$root = $PSScriptRoot

# portable node if it's there
$node = Join-Path $root "..\tools\nodejs"
if (Test-Path $node) { $env:PATH = "$node;$env:PATH" }

if (-not (Test-Path "$root\frontend\dist")) {
    Push-Location "$root\frontend"; npm install; npm run build; Pop-Location
}

# use .venv here, or the one from the older project
$python = "$root\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "$root\..\doc-intel\.venv\Scripts\python.exe" }

Set-Location "$root\backend"
& $python -m uvicorn main:app --host 127.0.0.1 --port 8001
