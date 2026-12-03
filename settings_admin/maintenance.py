"""Kopie zapasowe: ledger, baza ML i ustawienia (SQLite), manifest, weryfikacja, retencja, plan odtworzenia.

Ledger kopiuje istniejące ``SqliteTradeRepository.backup()``; pozostałe bazy to to samo API
backup SQLite. PostgreSQL (``DATABASE_URL``) tu nie jest kopiowany: manifest to zapisuje.
Odtworzenia nie wykonujemy automatycznie, ``restore_plan`` tylko opisuje kroki.
"""

import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from ml.ml_base.db import DEFAULT_DB
from ml.ml_base.ledger_schema import default_ledger_path
from ml.ml_base.trade_repository import SqliteTradeRepository

from . import settings_path

MANIFEST = "manifest.json"
KEEP_DEFAULT = 7
_OPS = {}          # op_id -> status; w pamięci procesu panelu


def backup_root():
    explicit = (os.getenv("BACKUP_DIR") or "").strip()
    return Path(explicit) if explicit else default_ledger_path().with_name("backups")


def sources():
    """nazwa -> ścieżka żywej bazy SQLite (tylko istniejące pliki)."""
    found = {"ledger.sqlite3": default_ledger_path(), "ml_events.sqlite3": Path(DEFAULT_DB),
             "settings.sqlite3": settings_path()}
    return {k: v for k, v in found.items() if v.is_file()}


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _integrity(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        con.close()


def _copy(name, src, dest):
    if name == "ledger.sqlite3":
        with SqliteTradeRepository(src, read_only=True) as repo:
            repo.backup(dest)
        return
    with open(dest, "xb"):
        pass
    con = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        target = sqlite3.connect(str(dest))
        try:
            con.backup(target)
        finally:
            target.close()
    finally:
        con.close()


def create(root=None, srcs=None, keep=KEEP_DEFAULT):
    """Tworzy zestaw kopii, weryfikuje go i dopiero potem stosuje retencję. Zwraca manifest."""
    root = Path(root or backup_root())
    srcs = srcs if srcs is not None else sources()
    if not srcs:
        raise RuntimeError("brak baz do skopiowania")
    need = sum(p.stat().st_size for p in srcs.values())
    root.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(root).free < need * 1.1:
        raise RuntimeError(f"za mało miejsca na kopię (potrzeba ok. {need // 2**20} MB)")
    name = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    folder = root / name
    folder.mkdir()
    try:
        files = {}
        for fname, src in srcs.items():
            _copy(fname, Path(src), folder / fname)
            files[fname] = dict(source=str(src), bytes=(folder / fname).stat().st_size,
                                sha256=_sha256(folder / fname))
        manifest = dict(name=name, created=time.time(), files=files,
                        postgres="nie kopiowany" if os.getenv("DATABASE_URL") else None)
        (folder / MANIFEST).write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        problems = verify(folder)
        if problems:
            raise RuntimeError("weryfikacja kopii nie powiodła się: " + "; ".join(problems))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)     # tylko katalog utworzony przez nas
        raise
    prune(root, keep)
    return manifest


def verify(folder):
    """Lista problemów (pusta = kopia poprawna): sumy SHA-256 i PRAGMA integrity_check."""
    folder = Path(folder)
    try:
        manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["brak lub uszkodzony manifest"]
    problems = []
    for fname, info in manifest["files"].items():
        path = folder / fname
        if not path.is_file():
            problems.append(f"{fname}: brak pliku")
        elif _sha256(path) != info["sha256"]:
            problems.append(f"{fname}: suma SHA-256 się nie zgadza")
        elif not _integrity(path):
            problems.append(f"{fname}: integrity_check nieudany")
    return problems


def list_backups(root=None):
    root = Path(root or backup_root())
    out = []
    for folder in root.glob("*/") if root.is_dir() else []:
        try:
            m = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append(dict(name=m["name"], created=m["created"], files=list(m["files"])))
    return sorted(out, key=lambda b: b["created"], reverse=True)


def prune(root, keep=KEEP_DEFAULT):
    """Zostawia ``keep`` najnowszych zestawów z manifestem; cudzych katalogów nie rusza."""
    for old in list_backups(root)[max(1, int(keep)):]:
        shutil.rmtree(Path(root) / old["name"], ignore_errors=True)


def restore_plan(name, root=None):
    """Opis odtworzenia, bez wykonywania. Najpierw weryfikuje kopię."""
    folder = Path(root or backup_root()) / Path(name).name
    problems = verify(folder)
    manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8")) if not problems else {}
    return dict(
        name=name, verified=not problems, problems=problems,
        steps=[dict(file=f, restore_to=i["source"], target_exists=Path(i["source"]).is_file(),
                    bytes=i["bytes"]) for f, i in manifest.get("files", {}).items()],
        warnings=["zatrzymaj bota i panel przed podmianą plików",
                  "zachowaj bieżące pliki jako .before-restore",
                  "po odtworzeniu LIVE_MODE ma pozostać quote"])


def start(root=None):
    """Uruchamia kopię w tle (duża baza ML). Zwraca op_id do odczytu statusu."""
    op = uuid.uuid4().hex[:8]
    _OPS[op] = dict(status="running", started=time.time())

    def run():
        try:
            _OPS[op].update(status="done", manifest=create(root))
        except Exception as e:
            _OPS[op].update(status="failed", error=str(e)[:300])
            try:
                from . import notify
                notify.emit("backup_failed", op, "Kopia zapasowa nieudana", str(e)[:200])
            except Exception:
                pass
    threading.Thread(target=run, name="backup", daemon=True).start()
    return op


def status(op):
    return _OPS.get(op)


# --- reset PAPER -----------------------------------------------------------------------

PAPER_CONFIRM = "RESET PAPER"
_HISTORY = """CREATE TABLE IF NOT EXISTS maintenance_history(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, actor TEXT NOT NULL,
    operation TEXT NOT NULL, backup TEXT, outcome TEXT NOT NULL)"""


def _log(actor, operation, backup, outcome):
    from . import _connect
    con = _connect()
    try:
        con.execute(_HISTORY)
        con.execute("INSERT INTO maintenance_history(ts, actor, operation, backup, outcome) "
                    "VALUES (?,?,?,?,?)", (time.time(), actor, operation, backup, outcome))
    finally:
        con.close()


def _counts(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        one = lambda q: con.execute(q).fetchone()[0]
        return dict(
            paper_trades=one("SELECT COUNT(*) FROM trades WHERE mode='PAPER'"),
            live_trades=one("SELECT COUNT(*) FROM trades WHERE mode='LIVE'"),
            live_positions=one("SELECT COUNT(*) FROM position_journal WHERE mode='LIVE'"),
            open_paper_positions=one("SELECT COUNT(*) FROM position_journal "
                                     "WHERE mode='PAPER' AND state != 'CLOSED'"))
    finally:
        con.close()


def reset_paper(apply=False, confirm="", actor="owner", ledger=None, root=None, srcs=None):
    """Kasuje zamkniętą historię PAPER z ledgera (istniejące ``prune_paper``: archiwum JSONL.gz,
    potem usunięcie). Zostają: LIVE, otwarte pozycje PAPER, ML, ustawienia, kopie, portfel PAPER.

    Bez ``apply`` tylko podgląd. Z ``apply`` wymaga potwierdzenia, świeżej zweryfikowanej kopii
    i zatrzymanego bota (blokada zapisu ledgera ją wymusza). Powtórka jest bezpieczna.
    """
    ledger = Path(ledger or default_ledger_path())
    before = _counts(ledger)
    if not apply:
        return dict(applied=False, will_delete=before["paper_trades"], keeps=before)
    if confirm != PAPER_CONFIRM:
        raise PermissionError(f"wpisz potwierdzenie: {PAPER_CONFIRM}")
    backup = create(root, srcs)["name"]            # błąd kopii przerywa, nic nie kasujemy
    try:
        with SqliteTradeRepository(ledger) as repo:    # zajęta blokada = bot działa: odmowa
            archive_dir = os.getenv("DEX_LEDGER_ARCHIVE_DIR") or str(ledger.parent / "archive")
            report = repo.prune_paper(1e12, archive_dir, apply=True)
        after = _counts(ledger)
        if (after["live_trades"], after["live_positions"]) != (
                before["live_trades"], before["live_positions"]):
            raise RuntimeError("LIVE zmienione podczas resetu PAPER: przywróć kopię " + backup)
    except BaseException as e:
        _log(actor, "reset_paper", backup, f"failed: {type(e).__name__}: {str(e)[:200]}")
        raise
    _log(actor, "reset_paper", backup, f"deleted {report['deleted']}")
    return dict(applied=True, deleted=report["deleted"], archive=report["archive"],
                backup=backup, keeps=after)
