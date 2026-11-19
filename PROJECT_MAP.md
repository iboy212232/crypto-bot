# Cryptobot Project Map

**Date:** 2026-11-19
**Built with:** graphify (code-only mode, AST-based extraction)

> Snapshot, not live documentation. The graph report and graph JSON in
> `graphify-out/` were rebuilt at commit `fd511f1`; refresh the graph and this
> map after structural changes.

---

## Overall Structure

```
cryptobot/
├── .env*                    # Environment config (15+ backup variants)
├ .env.example              # Example env config
├── .git/                   # Git repository
├── .gitea/                 # Gitea configuration
├── archives/               # Legacy trade data
│   └── dex_trades_legacy_2026-11-12.csv
├── deploy/                 # (empty) deployment config
├── docs/                   # Documentation (not extracted by graphify)
├── gui/
│   └── app.py              # GUI application (70KB) - community: app.py
├── ml/
│   ├── __init__.py         # ML package init
│   ├── ml_base/            # Core ML modules
│   │   ├── __init__.py
│   │   ├── autopsy.py      # Autopsy/autopsy-related
│   │   ├── adaptive_strategy.py
│   │   ├── evaluation.py
│   │   ├── features.py     # Feature extraction from pools
│   │   ├── fees.py         # Stage 13 fee analysis
│   │   ├── kol.py          # Stage 12 KOL consensus
│   │   ├── market_regime.py
│   │   ├── onchain.py      # Stage 9 on-chain intelligence
│   │   ├── predict.py      # Prediction logic
│   │   ├── rejection_observer.py
│   │   ├── schema.py       # Data schema definitions
│   │   ├── shadow.py       # Shadow mode / paper trading
│   │   ├── store.py        # **Core**: Decision storage, exit labeling, audit
│   │   ├── strategy_performance.py
│   │   ├── token_risk.py   # Stage 14 token risk scoring
│   │   └── train.py        # Training pipeline
│   ├── data/               # ML data directory
│   ├── tests/              # Test suite (20+ test files)
│   ├── INTEGRATION_NOTES.md
│   └── README.md
├── gui/app.py              # GUI app (44KB) - community: app.py
├── execution_quality.py    # Execution quality metrics
├── gmgn.py                 # GMGN API integration
├── live_check.py           # Live position checking
├── memory.py               # Bot memory/state management
├── README.md               # Project overview
├── requirements.txt
├── setup.sh                # Setup script
├── tests/
│   ├── test_execution_quality.py
│   └── test_token_safety.py
├── tools/
│   └── setup.py            # Tool setup
└── venv/                   # Python virtual environment
```

---

## Core Code Files (30 code files extracted by graphify)

| File | Size | Community | Key Role |
|------|------|-----------|---------|
| `dex_bot.py` | 49KB | `dex_bot.py` | Main bot entry point, orchestrates all systems |
| `memory.py` | 8KB | `memory.py` | State management: bucket, record, check, cooldown, save/load |
| `ai_advisor.py` | 5KB | `ai_advisor.py` | Advisor/decision support system |
| `jmgn.py` | 5KB | `dex_bot.py` | GMGN API client |
| `jupiter_exec.py` | 5KB | `Jupiter` | Jupiter exchange router/swap executor |
| `live_check.py` | 8KB | `LiveSource` | Live position/health checking |
| `execution_quality.py` | 5KB | - | Execution quality metrics |
| `setup.py` (tools/) | 11KB | - | Setup/cli tools |
| `app.py` (gui/) | 44KB | `app.py` | Graphical user interface |
| `store.py` (ml/ml_base/) | 10KB | `store.py` | Decision storage, exit labeling, audit infrastructure |
| `shadow.py` (ml/ml_base/) | 3KB | `store.py` | Paper trading / shadow mode logic |
| `features.py` (ml/ml_base/) | 79B | `dex_bot.py` | Feature extraction from pool data |
| `predict.py` (ml/ml_base/) | 70B | `dex_bot.py` | Prediction logic |
| `schema.py` (ml/ml_base/) | 285B | `store.py` | Data schema definitions |
| `autopsy.py` (ml/ml_base/) | 622B | - | Autopsy/analysis post-mortem |
| `train.py` (ml/ml_base/) | 5.5KB | - | Training pipeline |
| `__main__.py` (ml/ml_base/) | 79B | `store.py` | Module entry point |
| `INTEGRATION_NOTES.md` | 147B | - | Integration documentation |
| `test_store.py` | 3KB | `store.py` | Store-related tests |
| `test_shadow.py` | ~1KB | `store.py` | Shadow mode tests |
| `test_execution_quality.py` | 3.8KB | - | Execution quality tests |
| `test_token_safety.py` | 3KB | `Engine` | Token safety tests |
| `test_bot_capture.py` | ~4KB | `Engine` | Bot capture tests |
| `test_exit_rules.py` | ~3KB | `Engine` | Exit rule tests |
| `ai_advisor.py` imports/structure | | `ai_advisor.py` | Advisor logic |

---

## Community Structure (11 communities)

### Community 0 - "store.py" (26 nodes, cohesion: 0.06)
- `latest_candidate()`, `predict_candidate()`, `validate_features()`
- `on_paper_decision()`, `on_paper_outcome()`
- `readiness()`, `_train_candidate()`, `_audit_json()`
- **Weakly interconnected** - cohesion 0.06 (lowest)

### Community 1 - "Engine" (4 nodes, cohesion: 0.07)
- `Engine`, `BotCaptureTests`, `ExitRuleTests`, `LiveBuySafetyTests`
- **Core abstractions** - highest betweenness (0.184)

### Community 2 - "app.py" (17 nodes, cohesion: 0.07)
- `Bot`, `champion_from()`, `config_get()`, `external_pids()`
- `Handler`, `live_row()`, `_load_setup_module()`, `main()`
- GUI application scaffolding

### Community 3 - "dex_bot.py" (16 nodes, cohesion: 0.08)
- `cheap_ok()`, `entry_signal()`, `f()`, `get_json()`
- `main()`, `parse_pool()`, `_retry_after()`, `record()`
- Bot execution logic

### Community 4 - "Jupiter" (4 nodes, cohesion: 0.09)
- `Jupiter`, `JupiterError`, `_pct()`, `ExecutionQualityTests`
- Jupiter exchange integration

### Community 5 - "setup.py" (24 nodes, cohesion: 0.13)
- `load_keypair()`, `caution()`, `check_config()`
- `check_jupiter()`, `check_roundtrip()`, `check_rpc()`
- `check_state()`, `check_trade()`, validation suite

### Community 6 - "LiveSource" (5 nodes, cohesion: 0.11)
- `LiveSource`, `_num()`, `safety()`, `GmgnSafetyTests`
- `LiveSourceSafetyTests`
- Live data/source monitoring

### Community 7 - "memory.py" (16 nodes, cohesion: 0.16)
- `_band_age()`, `_band_liq()`, `_band_m5()`
- `bucket()`, `check()`, `cooldown()`, `_load()`, `_log_event()`
- Memory/state management (highest cohesion after memory.py itself)

### Community 8 - "ai_advisor.py" (15 nodes, cohesion: 0.15)
- `allow()`, `_audit()`, `_budget_ok()`, `confidence()`
- `_context()`, `_enabled()`, `_get_executor()`, `_parse()`
- Advisory/decision support

### Community 9-11 - Thin communities (<3 nodes, omitted from report)
- Not shown in report, explorable via `graphify query`

---

## God Nodes (Top 10 most connected)

| # | Node | Edges | Community |
|---|------|-------|-----------|
| 1 | `Engine` | 40 | Engine |
| 2 | `Jupiter` | 25 | Jupiter |
| 3 | `record_decision()` | 25 | store.py |
| 4 | `connect()` | 23 | store.py |
| 5 | `label_outcome()` | 15 | store.py |
| 6 | `LiveSource` | 14 | LiveSource |
| 7 | `snapshot()` | 14 | app.py |
| 8 | `JupiterError` | 13 | Jupiter |
| 9 | `train()` | 13 | store.py |
| 10 | `main()` | 12 | dex_bot.py |

---

## Key Structural Findings

### 1. `Engine` as Cross-Community Bridge (betweenness: 0.184)
- Connects `dex_bot.py` ↔ `memory.py` ↔ `store.py`
- `main() → Engine → _manage → _close_position` is the primary flow
- Every position closure must pass through this chain

### 2. `Jupiter` as Second Bridge (betweenness: 0.113)
- Connects `dex_bot.py` ↔ `setup.py`
- `main() → Jupiter` for swap execution
- `main() → Jupiter → .swap()` → order execution flow

### 3. `store.py` Weak Cohesion (0.06)
- Lowest cohesion score of any community
- Nodes are only loosely interconnected
- Suggests potential for module splitting

### 4. Import Dependency Chain
```
dex_bot.py (imports)
  ├── memory.py          # state management
  ├── store.py           # decision storage
  ├── jupiter_exec.py    # swap execution
  ├── live_check.py      # health checking
  ├── ai_advisor.py      # advisory support
  └── gmgn.py            # external API

ml/ml_base/store.py (imports)
  ├── connect()          # audit connection
  ├── record_decision()  # decision persistence
  ├── label_outcome()    # outcome labeling
  ├── record_exit_audit()# exit auditing
  └── on_paper_outcome() # paper mode outcomes
```

### 5. No import cycles detected
- Graph is a DAG (directed acyclic graph)
- Incremental updates safe from cycle-induced corruption

---

## Token Costs

- **Extraction:** 0 input · 0 output (code-only, AST-based)
- **Graph build:** No API calls needed
- **Full pipeline cost:** $0.00

---

## Graph Outputs (in `graphify-out/`)

| File | Description |
|------|-------------|
| `graph.json` | Raw graph data (1,398 nodes, 3,532 edges) |
| `GRAPH_REPORT.md` | Audit report with communities, god nodes, connections |
| `graph.html` | Interactive visualization |
| `.graphify_analysis.json` | Community analysis data |
| `.graphify_labels.json` | Community name mappings |
| `manifest.json` | File manifest for incremental updates |
| `cost.json` | Cumulative token cost tracker |
| `cache/` | Local AST extraction cache (not committed) |

---

## Suggested Improvements (from graph analysis)

1. **Split `store.py`** — cohesion 0.06 is very low; consider separating:
   - Decision storage/retrieval
   - Exit labeling/audit
   - Paper/trading mode logic

2. **Engine consolidation** — currently 40 edges, highest in graph
   - Consider if Engine should delegate to more specialized modules

3. **Memory/Store interface** — `memory.py` and `store.py` have tight coupling
   - Define clearer boundaries between state management and decision storage

4. **Jupiter integration** — bridge between dex_bot.py and setup.py
   - Could benefit from a dedicated router module

5. **Test coverage** — 20+ test files all import from core modules
   - Consider test fixtures that isolate communities

---

## Running Further Analysis

```
# Rebuild graph with docs included:
graphify . --no-code-only

# Query specific paths:
graphify query "Why does Engine connect dex_bot.py and memory.py?"

# Update incrementally after code changes:
graphify update .

# Cluster-only (re-label communities):
graphify cluster-only .

# Explore path between two nodes:
graphify path "Engine" "memory.py"
```
