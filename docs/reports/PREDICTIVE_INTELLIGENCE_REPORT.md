# CryptoBot — Predictive Intelligence: raport

**Status:** PARTIAL (infrastruktura i kontrakt gotowe; model nie trenowany — brak wystarczających danych).

## 1. Stan zastany
Istniały: features.py, schema.py, store.py, train.py (RF regressor, holdout mint-disjoint), predict.py, shadow.py, evaluation.py, model_registry.py. Brakowało: probability_positive, niepewność, interval, lineage w shadow, classifier path.

## 2. Zmiany
- `predict.py`: rozszerzony wynik o `probability_positive`, `probability_negative`, `expected_downside_pct`, `prediction_interval`, `uncertainty`, `uncertainty_method`, `model_id`, `model_version`, `schema_version`, `prediction_timestamp`, `regime`, `sample_support`. `action=RESEARCH_ONLY`, `can_place_trade=False`.
- `train.py`: dodano `train_classifier()` (RF + kalibracja izotoniczna, gated).
- `shadow.py`: `on_paper_decision` zapisuje lineage (model_id, version, schema, regime, uncertainty, probability).
- `store.py`: `record_shadow_prediction` rozszerzony addytywnie; `shadow_metrics` raportuje mean_uncertainty i mean_probability_positive.
- `dex_bot.py`: przekazuje reżim do shadow prediction.
- Testy: `ml/tests/test_predictive_intelligence.py`.

## 3. Metody
- Niepewność: spread predykcji drzew RF (std), oznaczony eksperymentalny (nie skalibrowany CI).
- Prawdopodobieństwo dodatniego wyniku: osobny klasyfikator (RandomForestClassifier + CalibratedClassifierCV isotonic), trenowany tylko przy wystarczających danych i obu klasach.
- Kalibracja klasyfikatora wyłącznie na części train (cv=3), nigdy na holdoucie.

## 4. Wyniki OOS
Brak wytrenowanego modelu w bieżącym środowisku (brak danych). Raport powie to wprost; nie tworzono syntetycznych rekordów.

## 5. Shadow lineage
Każda predykcja zapisuje decision_id, candidate_id, model_id, model_version, schema_version, regime, uncertainty, probability_positive, prediction_timestamp, estimated_net_return_pct.

## 6. Integracja registry
Registry istnieje; trening tworzy candidate; promocja gated. Auto-promocja pozostaje wyłączona (brak danych).

## 7. Granice bezpieczeństwa
ML nie autoryzuje transakcji (`can_place_trade=False`, `action=RESEARCH_ONLY`). Błędy ML nie blokują handlu. `_entries()`, `_manage()`, risk engine niezmienione.

## 8. Testy
- `ml.tests.test_predictive_intelligence`: 4 OK.
- Pełna suita ML: 323 OK (6 skipped). Runtime: 62 OK.

## 9. Ograniczenia
- Brak wytrenowanego modelu → probability_positive=None, uncertainty=None w runtime.
- Przedział predykcji eksperymentalny (pokrycie niezweryfikowane).
- Następny krok: zebrać dane (≥100 wierszy, ≥50 mintów), uruchomić train + train_classifier, zweryfikować OOS.

## 10. Rollback
Zmiany addytywne (nowe kolumny, nowe pola). Cofnąć commit; stare rekordy zachowują None.
