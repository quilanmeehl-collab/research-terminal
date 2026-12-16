#!/bin/bash
cd "$(dirname "$0")" || exit 1
echo "Updating Research Terminal. Your portfolio, notes and settings are kept."
REPO=$(python3 -c "import json;print(json.load(open('community.json'))['repo'])") || exit 1
TMP=$(mktemp -d)
curl -fsSL "https://github.com/$REPO/archive/refs/heads/main.zip" -o "$TMP/rt.zip" && unzip -q "$TMP/rt.zip" -d "$TMP" || { echo "Update failed. Nothing of yours was changed."; read -r -p "Press Enter to close." _; exit 1; }
SRC=$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -1)
lsof -ti tcp:8765 | xargs kill 2>/dev/null
rsync -a --exclude .venv --exclude data --exclude logs --exclude settings.txt --exclude portfolio.csv "$SRC"/ ./
chmod +x *.command
.venv/bin/python -m pip install -r requirements.txt -q --no-input --disable-pip-version-check
echo "Updated. Starting the terminal."
exec ./start_mac.command
