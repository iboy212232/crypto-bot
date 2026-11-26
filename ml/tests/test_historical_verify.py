import json, tempfile, unittest
from pathlib import Path

from ml.ml_base.historical.cli import main as hist_main


class TestHistoricalVerify(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def test_verify_empty_ok(self):
        rc = hist_main(["verify", "--data-dir", str(self.d)])
        self.assertEqual(rc, 0)

    def test_verify_bad_checksum(self):
        mdir = self.d / "manifests"
        mdir.mkdir(parents=True)
        f = self.d / "raw" / "a.bin"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"hello")
        from ml.ml_base.historical.checksum import sha256_file
        import json
        manifest = {
            "manifest_id": "m1",
            "schema_version": 1,
            "files": [{"path": str(f), "size": f.stat().st_size, "checksum": "deadbeef"}],
        }
        (mdir / "m.json").write_text(json.dumps(manifest))
        rc = hist_main(["verify", "--data-dir", str(self.d)])
        self.assertEqual(rc, 1)

    def test_verify_good(self):
        mdir = self.d / "manifests"
        mdir.mkdir(parents=True)
        f = self.d / "raw" / "a.bin"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"hello")
        from ml.ml_base.historical.checksum import sha256_file
        import json
        manifest = {
            "manifest_id": "m1",
            "schema_version": 1,
            "files": [{"path": str(f), "size": f.stat().st_size, "checksum": sha256_file(f)}],
        }
        (mdir / "m.json").write_text(json.dumps(manifest))
        rc = hist_main(["verify", "--data-dir", str(self.d)])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
