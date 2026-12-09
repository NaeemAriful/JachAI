#!/bin/bash
# Starts the app on port 8001. Codespaces opens it in a browser tab by itself.
cd "$(dirname "$0")/../backend"
echo "Starting JachAI One... if no tab opens, use the PORTS tab and open port 8001."
python -m uvicorn main:app --host 0.0.0.0 --port 8001
