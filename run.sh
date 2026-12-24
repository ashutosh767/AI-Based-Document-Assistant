#!/bin/sh
# Sets up a virtual environment on first run, then starts the app.
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  "${PYTHON:-python3.12}" -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt
fi
if [ ! -x .tesseract/bin/tesseract ] && ! command -v tesseract >/dev/null && [ -z "$TESSERACT_CMD" ]; then
  echo "Tesseract is not installed. On macOS run: brew install tesseract" >&2
fi
exec .venv/bin/python -m uvicorn docassist.main:app --host 127.0.0.1 --port "${PORT:-8000}"
