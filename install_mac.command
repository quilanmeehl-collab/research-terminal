#!/bin/bash
cd "$(dirname "$0")" || exit 1
echo "Research Terminal setup. This takes 5 to 10 minutes the first time."
PY=""
for v in python3.12 python3.13 python3.11 python3.10 python3; do
  if command -v "$v" >/dev/null 2>&1 && "$v" -c 'import sys; raise SystemExit(0 if (3,10)<=sys.version_info[:2]<=(3,13) else 1)'; then PY="$v"; break; fi
done
if [ -z "$PY" ]; then
  echo "Python 3.10 to 3.13 was not found. Install Python 3.12 from https://www.python.org/downloads/ and run this again."
  open "https://www.python.org/downloads/" 2>/dev/null
  read -r -p "Press Enter to close." _; exit 1
fi
echo "Using $PY"
[ -d .venv ] || "$PY" -m venv .venv || { echo "Could not create the environment."; read -r -p "Press Enter to close." _; exit 1; }
.venv/bin/python -m pip install --upgrade pip -q
echo "Installing packages (the long part)..."
.venv/bin/python -m pip install -r requirements.txt -q --no-input --disable-pip-version-check || { echo "Setup hit an error. Scroll up to see it."; read -r -p "Press Enter to close." _; exit 1; }
[ -f settings.txt ] || cp settings.example.txt settings.txt
[ -f portfolio.csv ] || cp portfolio.example.csv portfolio.csv
chmod +x start_mac.command update_mac.command 2>/dev/null
echo "Done. Starting the terminal. Next time, double-click start_mac.command"
exec ./start_mac.command
