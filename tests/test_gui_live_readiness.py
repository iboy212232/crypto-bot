from gui import app


def test_unauthenticated_live_setup_rejected(monkeypatch):
    monkeypatch.setattr(app, "GUI_AUTH_TOKEN", "")
    ok, message, _ = app.save_setup({"mode": "live", "confirm": "YES"})
    assert not ok and "GUI_AUTH_TOKEN" in message


def test_readiness_does_not_disclose_secrets(monkeypatch):
    monkeypatch.setattr(app, "GUI_AUTH_TOKEN", "test-secret")
    monkeypatch.setattr(app.live_gate, "LIVE_ENTRIES_APPROVED", True)
    values = {"LIVE_CONFIRM": "YES", "LIVE_STAGE": "1", "LIVE_ARM": "momentum_fast"}
    monkeypatch.setattr(app, "config_get", values.get)
    state = {"pos": {}}
    checks = app._live_readiness(state, "live", True)
    assert checks["blockers"] == []
    assert "test-secret" not in str(checks)
    state["live_review"] = {"x": {}}
    assert app._live_readiness(state, "live", True)["blockers"]
