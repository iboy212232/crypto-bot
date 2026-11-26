import tempfile, unittest
from pathlib import Path

from ml.ml_base.historical.checkpoint import load_checkpoint, save_checkpoint, mark_partition, is_completed


class TestHistoricalCheckpoint(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def test_save_load(self):
        save_checkpoint(self.d, {"partitions": {}})
        ck = load_checkpoint(self.d)
        self.assertEqual(ck, {"partitions": {}})

    def test_mark_and_resume(self):
        ck = {}
        mark_partition(ck, "p1", "completed", checksum="abc")
        save_checkpoint(self.d, ck)
        ck2 = load_checkpoint(self.d)
        self.assertTrue(is_completed(ck2, "p1", checksum="abc"))
        self.assertFalse(is_completed(ck2, "p1", checksum="xyz"))
        self.assertFalse(is_completed(ck2, "p2"))

    def test_corrupt_file_redownload(self):
        ck = {}
        mark_partition(ck, "p1", "completed", checksum="abc", path=str(self.d / "missing.bin"))
        self.assertFalse(is_completed(ck, "p1", path=str(self.d / "missing.bin"), checksum="abc"))


if __name__ == "__main__":
    unittest.main()
