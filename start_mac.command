#!/bin/bash
cd "$(dirname "$0")" || exit 1
[ -d .venv ] || exec ./install_mac.command
[ -f settings.txt ] || cp settings.example.txt settings.txt
[ -f portfolio.csv ] || cp portfolio.example.csv portfolio.csv
lsof -ti tcp:8765 | xargs kill 2>/dev/null
echo "Starting Research Terminal. Your browser opens by itself. Keep this window open, close it to stop."
exec .venv/bin/python server.py
