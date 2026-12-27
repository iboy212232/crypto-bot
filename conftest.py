"""Tests must not call the real Jupiter or write dex_shadow.jsonl w repo."""
import os

os.environ.setdefault("SHADOW_ENABLED", "false")
os.environ.setdefault("FX_OFFLINE", "1")
os.environ.setdefault("AI_ASK_FILE", os.devnull)   # the AI query counter does not litter the repo
