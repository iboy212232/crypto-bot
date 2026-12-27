"""Backups of SQLite databases, bot state, PAPER deposits and models; manifest, verification, restore plan.

The ledger copies the existing ``SqliteTradeRepository.backup()``; the other databases are the same API
backup SQLite. PostgreSQL (``DATABASE_URL``) is not copied here: the manifest records it.
We do not perform the restore automatically, ``restore_plan`` it only describes the steps.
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

from paper_wallet import wallet_file

from ml.ml_base.db import DEFAULT_DB
from ml.ml_base.ledger_schema import SCHEMA_VERSION as LEDGER_SCHEMA_VERSION, default_ledger_path
from ml.ml_base.trade_repository import SqliteTradeRepository

from . import settings_path

MANIFEST = "manifest.json"
KEEP_DEFAULT = 7
SECRETS_EXCLUDED = [".env", "WALLET_PRIVATE_KEY and key files", "NTFY_TOKEN", "API keys"]
_OPS = {}          # op_id -> status; in the memory of the dashboard process


def backup_root():
    explicit = (os.getenv("BACKUP_DIR") or "").strip()
    return Path(explicit) if explicit else default_ledger_path().with_name("backups")


def sources():
    """name -> path of a live SQLite database (existing files only)."""
    found = {"ledger.sqlite3": default_ledger_path(), "ml_events.sqlite3": Path(DEFAULT_DB),
             "settings.sqlite3": settings_path()}
    return {k: v for k, v in found.items() if v.is_file()}


def _runtime_files():
    state = Path(os.getenv("DEX_STATE_FILE") or "dex_state.json").absolute()
    stage = os.getenv("DEX_LIVE_STAGE_FILE") or state.parent / "dex_live_stage.json"
    found = {"dex_state.json": state, "dex_live_stage.json": Path(stage).absolute(),
             "dex_wallet.jsonl": Path(wallet_file(state)).absolute()}
    return {name: path for name, path in found.items() if path.is_file()}


def model_files():
    """Model files written by train.py (ml/models); the directory itself is not configurable."""
    import ml.ml_base
    return sorted((Path(ml.ml_base.__file__).resolve().parents[1] / "models").glob("*.joblib"))


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _open_readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


def _integrity(path):
    con = _open_readonly(path)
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
    con = _open_readonly(src)
    try:
        target = sqlite3.connect(str(dest))
        try:
            con.backup(target)
        finally:
            target.close()
    finally:
        con.close()


def create(root=None, srcs=None, keep=KEEP_DEFAULT):
    """Creates a set of backups, verifies it and only then applies retention. Returns the manifest."""
    root = Path(root or backup_root())
    default_backup = srcs is None
    srcs = sources() if default_backup else srcs
    runtime = _runtime_files() if default_backup else {}
    if not srcs and not runtime:
        raise RuntimeError("no files to copy")
    models = {f"models/{path.name}": path for path in model_files()} if default_backup else {}
    plain_files = {**runtime, **models}
    need = sum(p.stat().st_size for p in [*srcs.values(), *plain_files.values()])
    root.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(root).free < need * 1.1:
        raise RuntimeError(f"not enough space for the backup (about this much is needed: {need // 2**20} MB)")
    name = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    folder = root / name
    folder.mkdir()
    try:
        files = {}
        for fname, src in srcs.items():
            _copy(fname, Path(src), folder / fname)
            files[fname] = dict(source=str(src), bytes=(folder / fname).stat().st_size,
                                sha256=_sha256(folder / fname))
        if models:
            (folder / "models").mkdir()
        for fname, src in plain_files.items():
            dest = folder / fname
            shutil.copy2(src, dest)
            files[fname] = dict(source=str(src), bytes=dest.stat().st_size, sha256=_sha256(dest))
        manifest = dict(name=name, created=time.time(), files=files, format=1,
                        ledger_schema=LEDGER_SCHEMA_VERSION, secrets_excluded=SECRETS_EXCLUDED,
                        models=list(models),
                        note="the import does not promote models",
                        postgres="not copied" if os.getenv("DATABASE_URL") else None)
        if "ledger.sqlite3" in files:
            manifest["inventory"] = _counts(folder / "ledger.sqlite3")
        (folder / MANIFEST).write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        problems = verify(folder)
        if problems:
            raise RuntimeError("backup verification failed: " + "; ".join(problems))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)     # only a directory created by us
        raise
    prune(root, keep)
    return manifest


def verify(folder):
    """List of problems (empty = backup valid): SHA-256 sums and PRAGMA integrity_check."""
    folder = Path(folder)
    try:
        manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["missing or corrupted manifest"]
    problems = []
    for fname, info in manifest["files"].items():
        path = folder / fname
        if not path.is_file():
            problems.append(f"{fname}: no file")
        elif _sha256(path) != info["sha256"]:
            problems.append(f"{fname}: the SHA-256 sum does not match")
        elif path.suffix == ".sqlite3" and not _integrity(path):
            problems.append(f"{fname}: integrity_check failed")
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
    """Keeps ``keep`` of the newest sets with the manifest; does not touch other directories."""
    for old in list_backups(root)[max(1, int(keep)):]:
        shutil.rmtree(Path(root) / old["name"], ignore_errors=True)


def restore_plan(name, root=None):
    """A description of the restore, without executing. First it verifies the backup."""
    folder = Path(root or backup_root()) / Path(name).name
    problems = verify(folder)
    manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8")) if not problems else {}
    return dict(
        name=name, verified=not problems, problems=problems,
        steps=[dict(file=f, restore_to=i["source"], target_exists=Path(i["source"]).is_file(),
                    bytes=i["bytes"]) for f, i in manifest.get("files", {}).items()],
        warnings=["stop the bot and the dashboard before swapping files",
                  "keep the current files as .before-restore",
                  "after the restore LIVE_MODE must stay quote"])


def import_dry_run(name, root=None, target=None):
    """Read-only: whether the package is valid and what would happen to the target ledger.

    Duplikaty to ``trade_id`` present on both sides; a conflict is the same id with different
    results. Policy: existing target records win, nothing is overwritten.
    Applying the package is ``restore_plan`` (manually, with the bot stopped).
    """
    folder = Path(root or backup_root()) / Path(name).name
    problems = verify(folder)
    out = dict(name=name, verified=not problems, problems=problems, applies=False,
               policy="skip-existing")
    if problems:
        return out
    manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    out["compatible"] = manifest.get("ledger_schema") == LEDGER_SCHEMA_VERSION
    out["promotes_models"] = False
    target = Path(target or default_ledger_path())
    if not out["compatible"] or "ledger.sqlite3" not in manifest["files"] or not target.is_file():
        out["ledger"] = None
        return out
    query = "SELECT trade_id, mode, pnl_usd, pnl_sol, exit_ts FROM trades"
    src = _open_readonly(folder / 'ledger.sqlite3')
    dst = _open_readonly(target)
    try:
        mine = {r[0]: r[1:] for r in dst.execute(query)}
        theirs = {r[0]: r[1:] for r in src.execute(query)}
    finally:
        src.close()
        dst.close()
    dup = [t for t in theirs if t in mine]
    out["ledger"] = dict(package_trades=len(theirs), new=len(theirs) - len(dup),
                         duplicates=len(dup),
                         conflicts=sorted(t for t in dup if mine[t] != theirs[t])[:50])
    return out


def start_op(work, name):
    """Runs ``work`` in the background. Returns an op_id to read the status."""
    op = uuid.uuid4().hex[:8]
    _OPS[op] = dict(status="running", started=time.time())

    def run():
        try:
            _OPS[op].update(result=work(), status="done")
        except Exception as e:
            _OPS[op].update(error=str(e)[:300], status="failed")
    threading.Thread(target=run, name=name, daemon=True).start()
    return op


def start(root=None):
    """Runs the backup in the background (a large ML database)."""
    def work():
        try:
            return create(root)
        except Exception as e:
            try:
                from . import notify
                notify.emit("backup_failed", uuid.uuid4().hex[:8], "Backup failed", str(e)[:200])
            except Exception:
                pass
            raise
    return start_op(work, "backup")


def status(op):
    return _OPS.get(op)


def due(every_hours, root=None, now=None):
    """Whether the period since the last backup has passed (after a bot restart it makes no spare backup)."""
    last = max((b["created"] for b in list_backups(root)), default=0)
    return (now or time.time()) - last >= every_hours * 3600


def start_scheduler(every_hours=None, check_sec=600):
    """Backup every ``BACKUP_EVERY_HOURS`` (0 or none = disabled; an ML database can be on the order of GB)."""
    try:
        hours = float(os.getenv("BACKUP_EVERY_HOURS", "0") if every_hours is None else every_hours)
    except ValueError:
        hours = 0
    if hours <= 0:
        return False

    def loop():
        while True:
            try:
                if due(hours):
                    create()
            except Exception as e:
                try:
                    from . import notify
                    notify.emit("backup_failed", f"{time.time() // 3600:.0f}",
                                "Backup failed", str(e)[:200])
                except Exception:
                    pass                      # dedupe by the hour; an error will not stop the bot
            time.sleep(check_sec)
    threading.Thread(target=loop, name="backup-scheduler", daemon=True).start()
    return True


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
    con = _open_readonly(path)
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
    """Deletes the closed PAPER history from the ledger (existing ``prune_paper``: JSONL.gz archive,
    then deletion). Kept: LIVE, open PAPER positions, ML, settings, backups, the PAPER wallet.

    Without ``apply`` preview only. With ``apply`` requires confirmation, a fresh verified backup
    and a stopped bot (the ledger write lock enforces it). A repeat is safe.
    """
    ledger = Path(ledger or default_ledger_path())
    before = _counts(ledger)
    if not apply:
        return dict(applied=False, will_delete=before["paper_trades"], keeps=before)
    if confirm != PAPER_CONFIRM:
        raise PermissionError(f"type the confirmation: {PAPER_CONFIRM}")
    backup = create(root, srcs)["name"]            # a backup error aborts, we delete nothing
    try:
        with SqliteTradeRepository(ledger) as repo:    # the lock is held = the bot is running: refusal
            archive_dir = os.getenv("DEX_LEDGER_ARCHIVE_DIR") or str(ledger.parent / "archive")
            report = repo.prune_paper(1e12, archive_dir, apply=True, reset_pnl=True)
        after = _counts(ledger)
        if (after["live_trades"], after["live_positions"]) != (
                before["live_trades"], before["live_positions"]):
            raise RuntimeError("LIVE changed during the PAPER reset: restore the backup " + backup)
    except BaseException as e:
        _log(actor, "reset_paper", backup, f"failed: {type(e).__name__}: {str(e)[:200]}")
        raise
    _log(actor, "reset_paper", backup, f"deleted {report['deleted']}")
    return dict(applied=True, deleted=report["deleted"], archive=report["archive"],
                backup=backup, keeps=after)


# --- ML reset: training events / observations ---------------------------------------

ML_EVENTS_CONFIRM = "RESET ML EVENTS"
# Children before the parent (FK -> decisions). Not here: copy_live_*, copy_audit_events,
# model_registry, model_evaluations, adaptive_*, memory_* nor any snapshots.
ML_EVENT_TABLES = ("shadow_predictions", "decision_audits", "decisions", "rejections",
                   "observation_schedules", "scan_events", "scan_cycles")


def _ml_con(db, ledger=None):
    con = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=rw", uri=True, timeout=30,
                          isolation_level=None)
    ledger = Path(ledger) if ledger else default_ledger_path()
    attached = ledger.is_file()
    if attached:
        con.execute("ATTACH DATABASE ? AS led", (ledger.resolve().as_uri() + "?mode=ro",))
    return con, attached


# Extra scopes in the database only: (table, WHERE condition or None = whole). Models (the registry + files
# .joblib) are not here: the files are already in the backup, but the model reset still needs an active-model guard.
# The active/recommended adaptation profile and adaptive_we do not touch state (the safety state).
ML_SCOPES = {
    "events": ("RESET ML EVENTS", tuple((t, None) for t in ML_EVENT_TABLES)),
    "evaluations": ("RESET ML EVALUATIONS", (("model_evaluations", None),)),
    "adaptive": ("RESET ML ADAPTIVE", (
        ("adaptive_recommendations", None), ("adaptive_switches", None),
        ("adaptive_profiles", "status NOT IN ('ACTIVE','RECOMMENDED') AND activated_at IS NULL"))),
}


def _ml_counts(con, attached, scope="events"):
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    counts = {t: con.execute(f'SELECT COUNT(*) FROM "{t}"' + (f" WHERE {w}" if w else "")).fetchone()[0]
              for t, w in ML_SCOPES[scope][1] if t in have}
    orphaned = 0
    if scope == "events" and attached and "decisions" in have:       # ledger trades pointing to these decisions
        orphaned = con.execute("SELECT COUNT(*) FROM led.trades WHERE decision_id IN "
                               "(SELECT decision_id FROM decisions)").fetchone()[0]
    return counts, orphaned


def reset_ml_events(apply=False, confirm="", actor="owner", db=None, ledger=None,
                    root=None, srcs=None, scope="events"):
    """Deletes training events and observations from the ML database. Kept: LIVE copy-trading, the kill switch,
    models and their registry, scores, adaptation history, memory, snapshots, ledger and settings.

    The ledger keeps trades; te z ``decision_id`` to the deleted decisions become „detached”
    (reported in ``detached_ledger_trades``). Requires a stopped bot (the caller checks).
    """
    if scope not in ML_SCOPES:
        raise ValueError(f"unknown ML scope: {scope}")
    phrase, tables = ML_SCOPES[scope]
    if (os.getenv("DATABASE_URL") or "").strip():
        raise RuntimeError("ML reset for PostgreSQL is not supported")
    db = Path(db or DEFAULT_DB)
    con, attached = _ml_con(db, ledger)
    try:
        counts, orphaned = _ml_counts(con, attached, scope)
        if not apply:
            return dict(applied=False, will_delete=counts, detached_ledger_trades=orphaned,
                        confirm_phrase=phrase)
        if confirm != phrase:
            raise PermissionError(f"type the confirmation: {phrase}")
        backup = create(root, srcs)["name"]           # a backup error aborts, we delete nothing
        try:
            con.execute("BEGIN IMMEDIATE")
            for table, where in tables:
                if table in counts:
                    con.execute(f'DELETE FROM "{table}"' + (f" WHERE {where}" if where else ""))
            con.execute("COMMIT")
        except BaseException as e:
            if con.in_transaction:
                con.execute("ROLLBACK")
            _log(actor, f"reset_ml_{scope}", backup, f"failed: {type(e).__name__}: {str(e)[:200]}")
            raise
        _log(actor, f"reset_ml_{scope}", backup, f"deleted {sum(counts.values())}: {counts}")
        return dict(applied=True, deleted=counts, detached_ledger_trades=orphaned, backup=backup)
    finally:
        con.close()
