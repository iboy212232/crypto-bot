import os
import tempfile
import unittest
from unittest.mock import patch

import envfile


class EnvPathTest(unittest.TestCase):
    def test_next_to_state_file_when_set(self):
        with patch.dict(os.environ, {"DEX_STATE_FILE": "/app/data/dex_state.json"}, clear=False):
            os.environ.pop("ENV_FILE", None)
            self.assertEqual(envfile.env_path(), os.path.join("/app/data", ".env"))

    def test_explicit_wins_and_default_is_repo(self):
        with patch.dict(os.environ, {"ENV_FILE": "/x/.env"}):
            self.assertEqual(envfile.env_path(), "/x/.env")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ENV_FILE", None)
            os.environ.pop("DEX_STATE_FILE", None)
            self.assertEqual(envfile.env_path(), os.path.join(envfile.ROOT, ".env"))

    def test_load_migrates_old_file_once(self):
        d = tempfile.mkdtemp()
        old = os.path.join(d, "old.env")
        open(old, "w").write("ENVFILE_TEST_KEY=1\n")
        new = os.path.join(d, "data", ".env")
        os.makedirs(os.path.dirname(new))
        with patch.object(envfile, "ROOT", d), patch.dict(os.environ, {"ENV_FILE": new}):
            os.rename(old, os.path.join(d, ".env"))
            envfile.load()
            self.assertTrue(os.path.exists(new))
            open(new, "w").write("ENVFILE_TEST_KEY=2\n")
            envfile.load()                                  # does not overwrite an existing one
            self.assertEqual(open(new).read(), "ENVFILE_TEST_KEY=2\n")
        os.environ.pop("ENVFILE_TEST_KEY", None)


if __name__ == "__main__":
    unittest.main()
