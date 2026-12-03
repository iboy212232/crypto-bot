"""Ślad cen zamkniętej pozycji papierowej: wykres transakcji bez GeckoTerminal.

Bot dopisuje jedną linię JSON na zamkniętą pozycję (klucz: position_id); panel
czyta ją, gdy GeckoTerminal zwraca 429 albo nie ma świec.
"""
import json
import os


def trails_file(state_file):
    return os.getenv("DEX_TRAILS_FILE") or os.path.join(
        os.path.dirname(os.path.abspath(state_file)), "dex_trails.jsonl")


def save_trail(path, position_id, trail):
    if not position_id or not trail:
        return
    line = json.dumps({"position_id": position_id, "trail": trail}) + "\n"
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())


def load_trail(path, position_id):
    # shortcut: plik czytany w całości przy każdym otwarciu wykresu i nigdy nie
    # przycinany; przy dziesiątkach tysięcy transakcji dodać indeks lub retencję.
    if not position_id:
        return []
    found = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("position_id") == position_id:
                    found = row.get("trail") or []
    except FileNotFoundError:
        pass
    return found
