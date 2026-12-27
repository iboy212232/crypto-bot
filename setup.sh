#!/usr/bin/env bash
# Creates a venv and installs the libraries from requirements.txt
set -e
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
if [ ! -f .env ]; then
  python tools/setup.py
else
  echo "A .env file already exists - wizard skipped (run: python tools/setup.py)."
fi
echo
echo "Done. Activate the venv:  source venv/bin/activate"
echo "DEX bot (paper):        python dex_bot.py"
echo "Panel WWW:               python gui/app.py"
echo "Preflight before LIVE:    python live_check.py"
