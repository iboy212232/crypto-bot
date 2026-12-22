import json
import sqlite3

import pytest

from gui.micro_ai import payload, progress, score


def test_predictions_and_validation(tmp_path, monkeypatch):
    monkeypatch.setenv("MICRO_AI_DIR", str(tmp_path))
    assert not payload({})["ok"]
    model = {"base": 0, "trees": [[[1, 2, 1, 2], [0], [1]]]}
    data = {
        "model": model,
        "examples": {"a": [{"ts": 123}]},
        "report": {},
        "pairs": [],
        "bins": [],
        "wallets": [{"wallet": "a", "entries": 4, "fast": 2}],
        "start": 1,
        "stop": 2,
    }
    (tmp_path / "panel.json").write_text(json.dumps(data))
    assert "model" not in payload({}) and "examples" not in payload({})
    q = {"wallet": ["a"], "cost": ["2"], "others": ["0"], "hour": ["1"]}
    assert payload(q)["prediction"] == 0.5
    assert payload(dict(q, cost=["3"]))["prediction"] > 0.5
    assert payload(dict(q, part=["details"]))["rows"] == [{"ts": 123}]
    for k, v in [
        ("hour", "24"),
        ("others", "-1"),
        ("cost", "nan"),
        ("cost", "inf"),
        ("wallet", "../x"),
    ]:
        assert not payload(dict(q, **{k: [v]}))["ok"]
    with pytest.raises(ValueError):
        score({"base": 0, "trees": [[[0, 0, 0, 0]]]}, [0])


def test_progress_does_not_create_or_modify_db(tmp_path, monkeypatch):
    path = tmp_path / "candles.db"
    monkeypatch.setenv("MICRO_AI_CANDLES", str(path))
    assert not progress()["ok"] and not path.exists()
    db = sqlite3.connect(path)
    db.executescript("""
    CREATE TABLE jobs(state,bars);
    INSERT INTO jobs VALUES('pending',NULL),('data',300);
    CREATE TABLE requests(kind,status,n);
    INSERT INTO requests VALUES ('gmgn',429,3);
    CREATE TABLE limits(provider,ready,failures);
    """)
    db.close()
    stamp = path.stat().st_mtime_ns
    result = progress()
    assert result["bars"] == 300 and result["states"]["pending"] == 1
    assert result["requests"][0]["n"] == 3 and path.stat().st_mtime_ns == stamp


def test_collector_fixed_target(monkeypatch):
    from gui import candle_control as service

    calls = []
    monkeypatch.setattr(service.subprocess, "run", lambda args, **kw: calls.append(args))
    assert not service.execute("stop webui")["ok"]
    assert calls == []
    for action, state in [("stop", "exited"), ("start", "running")]:
        monkeypatch.setattr(service.subprocess, "check_output", lambda *a, **k: state)
        assert service.execute(action)["collector"] == state
        assert calls[-1] == ["docker", action, "cryptobot-gecko"]
    assert not service.execute("stop")["ok"]
