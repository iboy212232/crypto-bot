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
    ti.record_launch("m2", "DEP1", ts=20, db_path=db)  # duplicate ignored
    ti.record_launch("m3", "DEP2", ts=25, db_path=db)
    assert ti.prior_launches("DEP1", 20, db_path=db) == 1
    out = ti.record_intel("d1", "m2", ti.extract_intel(REPORT, "m2"), ts=30, db_path=db)
    assert out["deployer_prior_launches"] == 2 and out["pump_stream_seen"] is True
    assert ti.prior_launches(None, 30, db_path=db) is None


def test_stream_off_by_default_no_thread(monkeypatch):
    monkeypatch.setattr(ti, "PUMPPORTAL_STREAM", False)
    assert ti.start_stream(None) is None and ti.stream_seen("m") is None


def test_handle_message_routes_candidates_by_enabled_source(monkeypatch, tmp_path):
    ti._cands[ti._SRC_NEW].clear(); ti._cands[ti._SRC_MIG].clear()
    db = tmp_path / "t.sqlite3"
    monkeypatch.setattr(ti, "PUMPPORTAL_STREAM", False)
    monkeypatch.setenv("SCAN_SOURCES", "geckoterminal,pumpportal_migration")
    assert ti.handle_message({"mint": "M1", "txType": "migrate"}, db) == "migration"
    assert ti.handle_message({"mint": "N1", "traderPublicKey": "D", "txType": "create"}, db) == "new"
    assert ti.candidates(ti._SRC_MIG) == ["M1"]
    assert ti.candidates(ti._SRC_NEW) == []          # source disabled: we do not collect
    assert ti.handle_message({"foo": 1}, db) is None
    monkeypatch.setenv("SCAN_SOURCES", "pumpportal_new_token")
    ti.handle_message({"mint": "N2", "traderPublicKey": "D"}, db)
    assert ti.candidates(ti._SRC_NEW) == ["N2"] and ti.stream_seen("N2", db) is None


def test_candidates_ttl_dedupe_newest_first():
    ti._cands[ti._SRC_MIG].clear()
    ti.add_candidate(ti._SRC_MIG, "old", ts=-ti.CAND_TTL_SEC - 1)
    ti.add_candidate(ti._SRC_MIG, "a", ts=100)
    ti.add_candidate(ti._SRC_MIG, "b", ts=200)
    ti.add_candidate(ti._SRC_MIG, "a", ts=300)
    assert ti.candidates(ti._SRC_MIG, now=300 + 10) == ["a", "b"]
    assert ti.candidates(ti._SRC_MIG, limit=1, now=310) == ["a"]


def test_stream_starts_only_for_enabled_sources(monkeypatch):
    monkeypatch.setattr(ti, "PUMPPORTAL_STREAM", False)
    monkeypatch.setenv("SCAN_SOURCES", "geckoterminal,dexscreener_boosts")
    assert ti.start_stream(None) is None
    started = []
    monkeypatch.setattr(ti.threading, "Thread", lambda **k: type("T", (), {"start": lambda s: started.append(k)})())
    monkeypatch.setenv("SCAN_SOURCES", "pumpportal_migration")
    assert ti.start_stream(None) is not None and started
