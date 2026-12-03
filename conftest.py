"""Testy nie mogą wołać prawdziwego Jupitera ani pisać dex_shadow.jsonl w repo."""
import os

os.environ.setdefault("SHADOW_ENABLED", "false")
