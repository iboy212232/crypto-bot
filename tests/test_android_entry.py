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


class NoSoldersTests(unittest.TestCase):
    def test_paper_mode_executor_imports_without_solders(self):
        code = ("import sys; sys.modules['solders'] = None\n"
                "import jupiter_exec; jupiter_exec.Jupiter(None)")
        proc = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
