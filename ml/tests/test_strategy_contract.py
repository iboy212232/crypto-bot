import unittest

from ml.ml_base import strategy_contract as sc


class TestStrategyContract(unittest.TestCase):
    def setUp(self):
        sc.clear_registry()

    def test_param_spec_validate(self):
        spec = sc.ParamSpec(name="tp", default=0.1, min=0.01, max=1.0, step=0.01)
        ok, _ = spec.validate_value(0.10)
        self.assertTrue(ok)
        ok, _ = spec.validate_value(2.0)
        self.assertFalse(ok)
        ok, _ = spec.validate_value(0.0)
        self.assertFalse(ok)

    def test_manifest_invalid_status_raises(self):
        with self.assertRaises(ValueError):
            sc.StrategyManifest(strategy_id="arm3", status="bogus")

    def test_manifest_validate(self):
        m = sc.StrategyManifest(strategy_id="arm1", status="active", params={"tp": 0.1},
                                param_specs=[sc.ParamSpec(name="tp", default=0.1, min=0.01, max=1.0, step=0.01)])
        ok, errs = m.validate()
        self.assertTrue(ok, errs)

    def test_manifest_roundtrip(self):
        m = sc.StrategyManifest(strategy_id="arm1", version=2, status="candidate",
                                params={"tp": 0.1}, risk_profile="high", signal_horizon_min=10)
        d = m.to_dict()
        m2 = sc.StrategyManifest.from_dict(d)
        self.assertEqual(m2.strategy_id, m.strategy_id)
        self.assertEqual(m2.version, m.version)
        self.assertEqual(m2.status, m.status)
        self.assertEqual(m2.params, m.params)
        self.assertEqual(m2.signal_horizon_min, m.signal_horizon_min)
        m3 = sc.StrategyManifest.from_json(m.to_json())
        self.assertEqual(m3.strategy_id, m.strategy_id)

    def test_signal_roundtrip_and_expiry(self):
        sig = sc.StrategySignal(strategy_id="arm1", version=1, asset="pool1", mint="mint1",
                                direction="BUY", expires_at=1.0)
        d = sig.to_dict()
        sig2 = sc.StrategySignal.from_dict(d)
        self.assertEqual(sig2.direction, "BUY")
        self.assertTrue(sig2.is_expired(now=2.0))
        self.assertFalse(sig2.is_expired(now=0.5))

    def test_invalid_direction_raises(self):
        with self.assertRaises(ValueError):
            sc.StrategySignal(strategy_id="arm1", direction="FOO")

    def test_registry(self):
        m = sc.StrategyManifest(strategy_id="arm1", status="active")
        sc.register_manifest(m)
        self.assertIs(sc.get_manifest("arm1"), m)
        self.assertEqual(len(sc.list_manifests()), 1)
        self.assertEqual(len(sc.active_manifests()), 1)
        sc.clear_registry()
        self.assertEqual(len(sc.list_manifests()), 0)

    def test_default_manifests(self):
        manifests = sc.default_manifests()
        self.assertGreaterEqual(len(manifests), 1)
        for m in manifests:
            self.assertIn(m.status, sc.STRATEGY_STATUSES)
            ok, errs = m.validate()
            self.assertTrue(ok, errs)
        # register them
        sc.load_default_manifests(register=True)
        self.assertEqual(len(sc.list_manifests()), len(manifests))

    def test_manifest_version_helper(self):
        m = sc.StrategyManifest(strategy_id="armx", version=3)
        sc.register_manifest(m)
        self.assertEqual(sc.manifest_version("armx"), 3)
        self.assertIsNone(sc.manifest_version("nope"))

    def test_bump_version(self):
        m = sc.StrategyManifest(strategy_id="arm1", version=1)
        nv = m.bump_version(reason="test")
        self.assertEqual(nv, 2)
        self.assertEqual(m.version, 2)


if __name__ == "__main__":
    unittest.main()
