"""Testy nie mogą wołać prawdziwego Jupitera ani pisać dex_shadow.jsonl w repo."""
import os

os.environ.setdefault("SHADOW_ENABLED", "false")
os.environ.setdefault("FX_OFFLINE", "1")
os.environ.setdefault("AI_ASK_FILE", os.devnull)   # licznik zapytan AI nie śmieci w repo
