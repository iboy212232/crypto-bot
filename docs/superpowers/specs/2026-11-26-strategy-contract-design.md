# Design: Strategy Contract (Manifest + Signal) — Etap 1

## Cel
Ujednolicić opis strategii (ramion) i ich sygnałów w jeden wersjonowany kontrakt, bez zmiany zachowania handlu. Fundament dla rankingu/WAIT/alokacji (Etap 2-3).

## Non-goals
- Nie zmieniamy logiki wejść/wyjść.
- Nie włączamy adaptacji w runtime (zostaje OBSERVE_ONLY).
- Nie dodajemy GUI (Etap C osobno).

## Zmiany

### 1. Nowy moduł `ml/ml_base/strategy_contract.py`
- Enumy: `StrategyStatus` (ACTIVE/CANDIDATE/PAUSED/DISABLED/RETIRED), `SignalDirection` (BUY/SELL/HOLD/NO_SIGNAL).
- Dataclass `ParamSpec`: name, min, max, step, default, validation (str), description.
- Dataclass `StrategyManifest`: strategy_id, version, status, strategy_type, description, supported_markets, required_features, entry_conditions, exit_conditions, params (dict name->value), param_specs (list ParamSpec), min_liquidity_usd, risk_profile, signal_horizon_min, code_version, config_version, last_validated_at, metadata.
  - Metody: `to_dict()`, `from_dict()`, `validate()`, `bump_version()`.
- Dataclass `StrategySignal`: strategy_id, version, asset (pool/mint/name), direction, timestamp, expires_at, confidence, reasons (list), entry_levels (dict), exit_levels (dict), recommended_risk, snapshot_id, metadata.
  - Metody: `to_dict()`, `from_dict()`, `is_expired(now)`.
- Registry: `STRATEGY_REGISTRY` (dict), `register_manifest`, `get_manifest`, `list_manifests`, `active_manifests`, `manifests_for_market`.
- Domyślne manifesty z `ARMS`: funkcja `default_manifests()` zwraca 4 manifesty z parametrami i zakresami. Wywoływana leniwie (import ARMS wewnątrz).
- Helper `manifest_version(strategy_id)`.

### 2. DB (additive)
- Tabela `strategy_manifests`: manifest_id PK, strategy_id, version, status, manifest_json, created_at, updated_at.
- Tabela `strategy_signals`: signal_id PK, strategy_id, version, asset, direction, timestamp, expires_at, confidence, reasons_json, entry_levels_json, exit_levels_json, recommended_risk, snapshot_id, metadata_json, created_at.
- Store functions w `store.py`: `record_strategy_manifest`, `get_strategy_manifest`, `list_strategy_manifests`, `record_strategy_signal`, `list_strategy_signals`.

### 3. Integracja z dex_bot.py (additive, nie zmienia zachowania)
- W `_record_ml_decision`, payload entry audit dostaje `strategy_version`, `strategy_manifest_version`, `strategy_manifest` (id) oraz `signal_horizon_min`.
- `features` dostaje `strategy_version`? Nie — schema CATEGORICAL nie zmieniamy. Dodajemy do audit payload tylko.

### 4. Testy
- `ml/tests/test_strategy_contract.py`: walidacja manifest/signal, registry, default manifests z ARMS, serializacja round-trip, param ranges.

## Akceptacja
- Wszystkie istniejące testy przechodzą.
- Nowe testy przechodzą.
- Brak zmian w zachowaniu handlu (PAPER_ADAPTIVE_MODE bez zmian).
