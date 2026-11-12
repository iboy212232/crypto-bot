#!/usr/bin/env bash
# Tworzy venv i instaluje biblioteki z requirements.txt
set -e
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Utworzono .env - uzupełnij klucze (nie commituj tego pliku)."
fi
echo
echo "Gotowe. Aktywacja venv:  source venv/bin/activate"
echo "Bot CEX:                 python bot.py"
echo "Bot DEX (papier):        python dex_bot.py"
echo "Preflight przed LIVE:    python live_check.py"
