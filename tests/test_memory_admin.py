import importlib

import pytest


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEX_MEMORY_LOG", str(tmp_path / "m.jsonl"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import memory
    m = importlib.reload(memory)
    monkeypatch.setattr(m, "_connect", lambda: __import__("ml.ml_base.db", fromlist=["connect"]).connect(tmp_path / "t.sqlite3"))
    return m


def _fill(m):
    for i in range(10):
        m.record("momentum_fast", 5000, 10, 20, -15.0, "sl", 3)


def test_toggle_export_import_clear(mem):
    _fill(mem)
    assert mem.check("momentum_fast", 5000, 10, 20)[0] is False
    mem.set_enabled(False)
    assert mem.check("momentum_fast", 5000, 10, 20)[0] is True      # disabled does not block
    mem.set_enabled(True)
    data = mem.export_data()
    assert data["lessons"] and len(data["events"]) == 10
    assert mem.clear()["events"] == 10
    assert mem.check("momentum_fast", 5000, 10, 20)[0] is True
    assert mem.import_data(data, replace=True)["events"] == 10
    assert mem.check("momentum_fast", 5000, 10, 20)[0] is False
    with pytest.raises(ValueError):
        mem.import_data({"format": "x"})
