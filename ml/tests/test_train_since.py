from ml.ml_base import shadow


def test_train_since_parses_utc_date(monkeypatch):
    monkeypatch.delenv("ML_TRAIN_SINCE", raising=False)
    assert shadow._train_since() is None
    monkeypatch.setenv("ML_TRAIN_SINCE", "2026-12-08")
    assert shadow._train_since() == 1796688000.0
