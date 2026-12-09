#!/bin/bash
# Starts the app on port 8001. Codespaces opens it in a browser tab by itself.
cd "$(dirname "$0")/.."

# if setup didn't finish (e.g. it was interrupted), run it now
if ! python -c "import uvicorn" 2>/dev/null || [ ! -f frontend/dist/index.html ]; then
  echo "Setup isn't finished - running it now (a few minutes)..."
  bash .devcontainer/setup.sh
fi

echo "Starting JachAI One... if no tab opens, use the PORTS tab and open port 8001."
cd backend
python -m uvicorn main:app --host 0.0.0.0 --port 8001
