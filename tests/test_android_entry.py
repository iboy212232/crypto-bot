import logging
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import android_entry

ROOT = Path(__file__).resolve().parents[1]


class ConfigureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        patcher = mock.patch.dict(os.environ, {}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_env(self, text):
        Path(self.dir, ".env").write_text(text, encoding="utf-8")

    def test_live_in_env_file_is_forced_to_quote(self):
        self.write_env("LIVE_MODE=live\nLIVE_CONFIRM=YES\n")
        android_entry.configure(self.dir)
        self.assertEqual(os.environ["LIVE_MODE"], "quote")
        self.assertEqual(os.environ["LIVE_CONFIRM"], "")

    def test_every_data_path_is_inside_data_dir(self):
        log = android_entry.configure(self.dir)
        for name in android_entry.DATA_FILES:
            self.assertEqual(os.path.dirname(os.environ[name]), self.dir, name)
        self.assertEqual(os.path.dirname(log), self.dir)

    def test_env_file_wins_over_phone_profile(self):
        self.write_env("POSITION_TICK_SEC=3\n")
        android_entry.configure(self.dir)
        self.assertEqual(os.environ["POSITION_TICK_SEC"], "3")

    def test_phone_profile_applies_without_env_file(self):
        android_entry.configure(self.dir)
        self.assertEqual(os.environ["POSITION_TICK_SEC"], "10")

    def test_oversized_log_is_trimmed_to_its_tail(self):
        log = Path(self.dir, "bot.log")
        log.write_bytes(b"a" * android_entry.LOG_MAX_BYTES + b"END\n")
        android_entry.configure(self.dir)
        self.assertLessEqual(log.stat().st_size, android_entry.LOG_MAX_BYTES // 2)
        self.assertTrue(log.read_bytes().endswith(b"END\n"))


    def test_running_log_bounds_and_redaction(self):
        path = Path(self.dir, "bot.log")
        os.environ["AI_ADVISOR_KEY"] = "private-value"
        log = android_entry.BotLog(path)
        self.addCleanup(log.stream.close)
        with mock.patch.object(android_entry, "LOG_MAX_BYTES", 512):
            for i in range(100):
                log.write(f"line {i} private-value https://example.org/xyz?token=abc\n")
        text = path.read_text()
        self.assertLessEqual(path.stat().st_size, 512)
        self.assertIn("line 99", text)
        self.assertNotIn("private-value", text)
        self.assertNotIn("xyz", text)

    def test_old_log_share_skips_partial_lines_and_masks_keys(self):
        import android_api

        self.write_env("JUPITER_API_KEY=old-key\n")
        path = Path(self.dir, "bot.log")
        path.write_text("a" * 70000 + "partial\nold-key\nAuthorization: Bearer abc\nOK\n")
        tail = android_api.log_tail(self.dir)
        self.assertIn("OK", tail)
        for value in ("partial", "old-key", "abc"):
            self.assertNotIn(value, tail)


class NoSoldersTests(unittest.TestCase):
    def test_paper_mode_executor_imports_without_solders(self):
        code = ("import sys; sys.modules['solders'] = None\n"
                "import jupiter_exec; jupiter_exec.Jupiter(None)")
        proc = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()


def test_phone_log_formatter_tags_sources():
    fmt = android_entry.PhoneLogFormatter("%(levelname)s [%(phone_module)s] %(message)s")
    for func, module in (("scan","scanner"), ("_rpc_hard","rpc"), ("_risk_mult","risk"),
                         ("_entries","executor"), ("_rugcheck","rugcheck"), ("main","bot")):
        record = logging.LogRecord("dexbot", logging.WARNING, "dex_bot.py", 1,
                                   "test %d", (4,), None, func)
        assert fmt.format(record) == f"WARNING [{module}] test 4"
