"""Durability: processes, locks, database loss, full disk, a kill during a write."""

import os
import random
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from ml.ml_base import ledger_schema, trade_repository
from ml.ml_base.ledger_lock import lock_path
from ml.ml_base.trade_repository import (
    LedgerError,
    LedgerUnavailable,
    LedgerWriterLocked,
    SqliteTradeRepository,
    new_position_id,
)
from tests.ledger_helpers import ROOT, LedgerTestCase, closed, intent, live, position

POSIX = os.name == "posix"

PRELUDE = (
    "import os, signal, sys, time\n"
    "from ml.ml_base.trade_repository import *\n"
    "from tests.ledger_helpers import closed, intent, live, position\n"
    "path = sys.argv[1]\n"
)


class Crash(BaseException):
    """An interruption not caught by ``except Exception`` (like KeyboardInterrupt)."""


class ProcessCase(LedgerTestCase):
    def spawn(self, body, *args):
        proc = subprocess.Popen(
            [sys.executable, "-B", "-c", PRELUDE + body, str(self.path), *args], cwd=ROOT,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        def cleanup():
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=30)

        self.addCleanup(cleanup)
        return proc

    def run_script(self, body, *args):
        proc = self.spawn(body, *args)
        out, err = proc.communicate(timeout=90)
        return proc.returncode, out, err

    def line(self, proc):
        timer = threading.Timer(60, proc.kill)
        timer.start()
        try:
            text = proc.stdout.readline().strip()
        finally:
            timer.cancel()
        self.assertTrue(text, "the process ended without a response")
        return text


class WriterLockTests(ProcessCase):
    HOLD = ("repo = SqliteTradeRepository(path)\n"
            "print('locked', flush=True)\n"
            "sys.stdin.readline()\n")

    def test_second_writer_in_same_process_is_rejected(self):
        with self.assertRaises(LedgerWriterLocked):
            SqliteTradeRepository(self.path)
        self.assertEqual(self.reader().page().total, 0)

    @unittest.skipUnless(POSIX, "symbolic links")
    def test_other_path_spelling_uses_same_lock(self):
        alias = self.dir / "alias.sqlite3"
        alias.symlink_to(self.path)
        self.assertEqual(lock_path(alias), lock_path(self.path))
        with self.assertRaises(LedgerWriterLocked):
            SqliteTradeRepository(alias)

    def test_close_releases_and_disables_writer(self):
        old = self.repo
        old.close()
        old.close()
        with self.assertRaises(LedgerWriterLocked):
            old.open_position(position())
        self.writer().open_position(position())

    def test_failed_open_does_not_keep_the_lock(self):
        self.repo.close()
        with patch.object(SqliteTradeRepository, "_read_epoch", side_effect=Crash()):
            with self.assertRaises(Crash):
                SqliteTradeRepository(self.path)
        self.writer()

    def test_another_process_is_locked_out_until_holder_dies(self):
        self.repo.close()
        holder = self.spawn(self.HOLD)
        self.assertEqual(self.line(holder), "locked")
        with self.assertRaises(LedgerWriterLocked):
            SqliteTradeRepository(self.path)
        code, _, err = self.run_script("SqliteTradeRepository(path)\n")
        self.assertNotEqual(code, 0)
        self.assertIn("LedgerWriterLocked", err)
        self.assertEqual(self.reader().page().total, 0)  # the reader works next to the writer
        holder.kill()                                     # without cleanup
        holder.wait(timeout=30)
        self.writer().open_position(position())

    def test_two_simultaneous_processes_get_exactly_one_writer(self):
        self.repo.open_position(position())
        self.repo.close()
        go = self.dir / "go"
        body = ("print('ready', flush=True)\n"
                "while not os.path.exists(sys.argv[2]): time.sleep(0.001)\n"
                "try:\n"
                "    repo = SqliteTradeRepository(path)\n"
                "except LedgerWriterLocked:\n"
                "    print('locked-out', flush=True)\n"
                "else:\n"
                "    print('created' if repo.close_position(closed()).created else 'repeat',"
                " flush=True)\n"
                "sys.stdin.readline()\n")
        procs = [self.spawn(body, str(go)) for _ in range(2)]
        for proc in procs:
            self.assertEqual(self.line(proc), "ready")
        go.touch()
        self.assertEqual(sorted(self.line(p) for p in procs), ["created", "locked-out"])
        self.assertEqual(self.count("trades"), 1)

    def test_stale_writer_is_fenced_even_if_lock_is_bypassed(self):
        old = self.repo
        if os.name == "nt":
            # Windows blocks deleting an open file. Simulate a second lock file.
            with patch("ml.ml_base.ledger_lock.lock_path", return_value=lock_path(self.path).with_suffix(".other")):
                new = self.writer()
        else:
            lock_path(self.path).unlink()
            new = self.writer()
        with self.assertRaises(LedgerWriterLocked):
            old.open_position(position("old"))
        new.open_position(position("new"))
        self.assertEqual(self.sql("SELECT position_id FROM position_journal"), [("new",)])

    @unittest.skipUnless(hasattr(os, "fork"), "requires fork")
    def test_forked_child_cannot_write(self):
        code = ("repo = SqliteTradeRepository(path)\n"
                "pid = os.fork()\n"
                "if pid == 0:\n"
                "    try:\n"
                "        repo.open_position(position('child'))\n"
                "    except LedgerWriterLocked:\n"
                "        os._exit(7)\n"
                "    os._exit(0)\n"
                "print(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]))\n")
        self.repo.close()
        returncode, out, err = self.run_script(code)
        self.assertEqual((returncode, out.strip()), (0, "7"), err)
        self.assertEqual(self.count("position_journal"), 0)

    def test_threads_sharing_writer_close_once(self):
        self.repo.open_position(position())
        results, errors = [], []
        barrier = threading.Barrier(8)

        def worker():
            try:
                barrier.wait(timeout=30)
                results.append(self.repo.close_position(closed()))
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(errors, [])
        self.assertEqual(sum(r.created for r in results), 1)
        self.assertEqual((self.count("trades"), self.count("ledger_outbox")), (1, 1))


class ConnectionLossTests(LedgerTestCase):
    def setUp(self):
        super().setUp()
        self.repo.open_position(position())
        self.repo.open_position(live())

    def assert_unavailable(self):
        for call in (lambda: self.repo.close_position(closed()),
                     lambda: self.repo.prepare_execution("L1", intent()),
                     lambda: self.repo.page()):
            with self.assertRaises(LedgerUnavailable):
                call()

    def test_vanished_file_is_reported_and_never_recreated(self):
        away = self.dir / "away"
        self.path.rename(away)
        self.assert_unavailable()
        self.assertFalse(self.path.exists())
        away.rename(self.path)
        self.assertTrue(self.repo.close_position(closed()).created)

    def test_corrupted_file_is_reported(self):
        original = self.path.read_bytes()
        for suffix in ("-wal", "-shm"):
            self.assertFalse(self.path.with_name(self.path.name + suffix).exists())
        self.path.write_bytes(b"x" * 8192)
        self.assert_unavailable()
        self.path.write_bytes(original)
        self.assertTrue(self.repo.prepare_execution("L1", intent()).may_submit)

    def test_io_error_during_write_rolls_back_and_retry_works(self):
        cases = (("after_trade_insert", lambda: self.repo.close_position(closed())),
                 ("before_intent_commit",
                  lambda: self.repo.prepare_execution("L1", intent())))
        for point, call in cases:
            with self.subTest(point=point):
                version = self.repo.version()

                def fault(name, point=point):
                    if name == point:
                        raise sqlite3.OperationalError("disk I/O error")

                with patch.object(self.repo, "_fault", side_effect=fault):
                    with self.assertRaisesRegex(LedgerUnavailable, "disk I/O"):
                        call()
                self.assertEqual(self.repo.version(), version)
                result = call()
                self.assertTrue(getattr(result, "created", getattr(result, "may_submit", None)))
        self.assertEqual(self.repo.check_consistency(), [])

    def test_locked_database_reports_unavailable_and_can_be_retried(self):
        blocker = sqlite3.connect(self.path, isolation_level=None)
        blocker.execute("BEGIN IMMEDIATE")
        try:
            with patch.object(ledger_schema, "BUSY_TIMEOUT_SEC", 0.05):
                with self.assertRaises(LedgerUnavailable):
                    self.repo.close_position(closed())
                with self.assertRaises(LedgerUnavailable):
                    self.repo.prepare_execution("L1", intent())
        finally:
            blocker.execute("ROLLBACK")
            blocker.close()
        self.assertTrue(self.repo.close_position(closed()).created)
        self.assertTrue(self.repo.prepare_execution("L1", intent()).may_submit)


class FullDiskTests(ProcessCase):
    BIG = {"blob": "x" * 400_000}

    def test_sqlite_full_rolls_back_and_forbids_submission(self):
        self.repo.open_position(position())
        self.repo.open_position(live())
        pages = self.sql("PRAGMA page_count")[0][0]
        real_open = ledger_schema.open_sqlite

        def limited(path, mode="rw"):
            con = real_open(path, mode)
            con.execute(f"PRAGMA max_page_count={pages}")
            return con

        version = self.repo.version()
        with patch.object(trade_repository, "open_sqlite", limited):
            for call in (
                    lambda: self.repo.close_position(closed(exit_context=self.BIG)),
                    lambda: self.repo.prepare_execution(
                        "L1", intent(request_id="r" * 400_000))):
                with self.assertRaisesRegex(LedgerUnavailable, "full"):
                    call()
        self.assertEqual(self.repo.version(), version)
        self.assertEqual((self.count("trades"), self.count("trade_executions")), (0, 0))
        self.assertEqual(self.repo.check_consistency(), [])
        self.assertTrue(self.repo.close_position(closed(exit_context=self.BIG)).created)

    @unittest.skipUnless(POSIX, "requires RLIMIT_FSIZE")
    def test_operating_system_refuses_to_grow_files(self):
        self.repo.open_position(position())
        self.repo.close()
        body = ("import resource\n"
                "repo = SqliteTradeRepository(path)\n"
                "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
                "resource.setrlimit(resource.RLIMIT_FSIZE, (65536, 65536))\n"
                "try:\n"
                "    repo.close_position(closed(exit_context={'blob': 'x' * 400000}))\n"
                "except LedgerUnavailable:\n"
                "    print('unavailable', flush=True)\n"
                "    os._exit(0)\n"
                "print('written')\n")
        code, out, err = self.run_script(body)
        self.assertEqual((code, out.strip()), (0, "unavailable"), err)
        repo = self.writer()
        self.assertEqual(repo.check_consistency(), [])
        self.assertEqual(self.count("trades"), 0)
        self.assertTrue(repo.close_position(closed()).created)


class KilledProcessTests(ProcessCase):
    def test_interruption_inside_close_rolls_everything_back(self):
        for point in ("after_trade_insert", "after_journal_update", "before_commit"):
            with self.subTest(point=point):
                pid = new_position_id()
                self.repo.open_position(position(pid))
                version = self.repo.version()

                def fault(name, point=point):
                    if name == point:
                        raise Crash()

                with patch.object(self.repo, "_fault", side_effect=fault):
                    with self.assertRaises(Crash):
                        self.repo.close_position(closed(pid))
                repo = self.restart()
                self.assertEqual(repo.version(), version)
                self.assertEqual([e.status for e in repo.load_open_positions()
                                  if e.position.position_id == pid], ["OPEN"])
                self.assertTrue(repo.close_position(closed(pid)).created)
        self.assertEqual((self.count("trades"), self.count("ledger_outbox")), (3, 3))

    def kill_at(self, point, call):
        body = ("repo = SqliteTradeRepository(path)\n"
                "def fault(name):\n"
                "    if name == sys.argv[2]:\n"
                "        os.kill(os.getpid(), signal.SIGKILL)\n"
                "repo._fault = fault\n" + call + "\n")
        code, _, err = self.run_script(body, point)
        self.assertEqual(code, -signal.SIGKILL, err)

    @unittest.skipUnless(POSIX, "requires SIGKILL")
    def test_killed_before_and_after_close_commit(self):
        for point, expected in (("after_trade_insert", 0), ("before_commit", 0),
                                ("after_commit", 1)):
            with self.subTest(point=point):
                self.repo.open_position(position(point))
                self.repo.close()
                self.kill_at(point, f"repo.close_position(closed({point!r}))")
                self.repo = self.writer()
                found = self.sql("SELECT COUNT(*) FROM trades WHERE position_id=?", (point,))
                self.assertEqual(found[0][0], expected)
                result = self.repo.close_position(closed(point))
                self.assertEqual(result.created, expected == 0)
        self.assertEqual(self.count("trades"), 3)
        self.assertEqual(self.repo.check_consistency(), [])

    @unittest.skipUnless(POSIX, "requires SIGKILL")
    def test_killed_around_intent_commit(self):
        for point, expected in (("before_intent_commit", 0), ("after_intent_commit", 1)):
            with self.subTest(point=point):
                self.repo.open_position(live(point))
                self.repo.close()
                self.kill_at(point, f"repo.prepare_execution({point!r}, intent({point!r}))")
                self.repo = self.writer()
                self.assertEqual(len(self.repo.executions(point)), expected)
                # After a restart a send is allowed only when the intent was never recorded.
                replay = self.repo.prepare_execution(point, intent(point))
                self.assertEqual(replay.may_submit, expected == 0)

    @unittest.skipUnless(POSIX, "requires SIGKILL")
    def test_random_kills_during_continuous_writing(self):
        self.repo.close()
        body = ("repo = SqliteTradeRepository(path)\n"
                "repo.recover_closing()\n"
                "print('go', flush=True)\n"
                "i = 0\n"
                "while True:\n"
                "    pid = f'{sys.argv[2]}-{i}'\n"
                "    repo.open_position(position(pid))\n"
                "    repo.mark_closing(pid)\n"
                "    repo.close_position(closed(pid))\n"
                "    print(pid, flush=True)\n"
                "    i += 1\n")
        rng = random.Random(20261129)
        acknowledged = []
        for round_number in range(6):
            proc = self.spawn(body, str(round_number))
            self.assertEqual(self.line(proc), "go")
            acknowledged.append(self.line(proc))
            time.sleep(rng.uniform(0.0, 0.15))
            proc.kill()
            rest, _ = proc.communicate(timeout=30)
            # The last line may have been cut off midway - we take only full ones.
            acknowledged += rest.split("\n")[:-1]
        repo = self.writer()
        repo.recover_closing()
        self.assertEqual(repo.check_consistency(), [])
        stored = {row[0] for row in self.sql("SELECT position_id FROM trades")}
        self.assertEqual(set(acknowledged) - stored, set(), "a confirmed transaction was lost")
        self.assertEqual(self.count("trades"), self.count("ledger_outbox"))
        self.assertGreater(len(stored), 6)


if __name__ == "__main__":
    unittest.main()
