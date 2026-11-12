#!/usr/bin/env bash
# Tworzy venv i instaluje biblioteki z requirements.txt
set -e
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
if [ ! -f .env ]; then
  python tools/setup.py
else
  echo "Plik .env już istnieje - kreator pominięty (uruchom: python tools/setup.py)."
fi
echo
echo "Gotowe. Aktywacja venv:  source venv/bin/activate"
echo "Bot DEX (papier):        python dex_bot.py"
echo "Panel WWW:               python gui/app.py"
echo "Preflight przed LIVE:    python live_check.py"
