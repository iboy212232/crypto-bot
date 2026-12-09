import token_intel as ti

REPORT = {"totalHolders": 80, "creator": "DEP1", "mintAuthority": None, "freezeAuthority": "X",
          "risks": [{"name": "Low liquidity", "level": "danger"}, {"name": "Top holders", "level": "warn"}],
          "markets": [{"lp": {"lpLockedPct": 12.5}}, {"lp": {"lpLockedPct": 99}}], "score_normalised": 40}


def test_extract_full_report():
    i = ti.extract_intel(REPORT, "abcpump")
    assert i["holders"] == 80 and i["creator"] == "DEP1" and i["pump_suffix"] is True
    assert i["mint_authority_set"] is False and i["freeze_authority_set"] is True
    assert i["lp_locked_pct_max"] == 99 and i["risk_danger"] == ["Low liquidity"]
    assert i["rugcheck_score"] == 40


def test_missing_data_is_none_not_zero():
    i = ti.extract_intel(None, "abc")
    assert i["holders"] is None and i["mint_authority_set"] is None and i["lp_locked_pct_max"] is None
    assert i["pump_suffix"] is False and i["risk_names"] == []


def test_record_and_prior_launches(tmp_path, monkeypatch):
    db = tmp_path / "t.sqlite3"
    monkeypatch.setattr(ti, "PUMPPORTAL_STREAM", True)
    ti.record_launch("m1", "DEP1", ts=10, db_path=db)
    ti.record_launch("m2", "DEP1", ts=20, db_path=db)
    ti.record_launch("m2", "DEP1", ts=20, db_path=db)  # duplikat ignorowany
    ti.record_launch("m3", "DEP2", ts=25, db_path=db)
    assert ti.prior_launches("DEP1", 20, db_path=db) == 1
    out = ti.record_intel("d1", "m2", ti.extract_intel(REPORT, "m2"), ts=30, db_path=db)
    assert out["deployer_prior_launches"] == 2 and out["pump_stream_seen"] is True
    assert ti.prior_launches(None, 30, db_path=db) is None


def test_stream_off_by_default_no_thread(monkeypatch):
    monkeypatch.setattr(ti, "PUMPPORTAL_STREAM", False)
    assert ti.start_stream(None) is None and ti.stream_seen("m") is None
