# SEI (Self-Evolving Intelligence) — assessment of the concept and recommendations

**Date:** 2026-12-04
**Status:** a conceptual analysis. No audit of the repo or the server; assessments of existing elements are guesses from module names.

## Verdict

The vision is coherent, but the order of the stages is inverted. Roughly a third of it fits the real CryptoBot: the **research and validation** layer (a “Research Lab” inside the bot). The rest makes sense only after it is shown that any strategy earns money after costs.

## Strengths of the concept
- The DB as the source of truth, integration with the existing bot instead of a second system.
- No keys and no Live Trading on the AI side.
- Champion/Challenger with a rollback.
- A separate stage 0 (read-only audit).
- Metrics broader than win rate.

## Main reservations

1. **A local 1.5–4B LLM on a low-end CPU will be neither a trader nor a code engineer.** A few tokens/s, weak tool use and code editing. Trading decisions should be made by a tabular model (LightGBM) plus rules. The LLM only as an analyst and report author.
2. **Overfitting with autonomous experiments.** Hundreds of variants on limited data will produce false discoveries. Needed: a holdout hidden from the AI, a trial counter (deflated Sharpe), a minimum number of trades, confidence intervals, validation across regimes.
3. **Paper trading on Solana overstates results** (slippage, failed transactions, liquidity). The earlier Jito bundle bug (quote amounts booked as fills) confirms this.
4. **Protection of the validators must be technical:** a separate repo or a read-only mount, a separate evaluator container, no wallet key in the SEI process. Plus prompt injection from token metadata and on-chain data.
5. **Too much architecture.** Eight agent roles is excessive. One worker with a queue in Postgres (`SKIP LOCKED`) is enough. The Decision Engine exposes intents only; execution and the risk gates stay in the existing engine.
6. **A remote GPU is almost unnecessary.** Tabular models and backtesting are CPU work. The Compute Provider Manager is a premature abstraction.
7. **Resources are tight:** full swap, other services about 1.4 GB RAM, 4 threads. One heavy job at a time, cgroup/`nice` limits, night windows.

## What makes sense

- An experiment registry and validation with a sealed holdout.
- Shadow Champion/Challenger on the same signal stream.
- A tabular model for scoring signals.
- Reports and result analysis by a cheap or free LLM.
- A job queue and resource limits.

## What not to do (for now)

- An autonomous LLM-based trader.
- Autonomous evolution of code and architecture.
- Several ML frameworks at once (Optuna, XGBoost, CatBoost).
- A second data store or many new tables “just in case”.
- A local LoRA, a remote GPU, many agents with roles.

## What the concept lacks

- Proof that any current strategy has a positive net expectancy after costs (to be confirmed by the owner).
- Control of future data leakage (time-aligned features).
- A kill switch for SEI itself and an API budget.
- Numeric PASS/FAIL criteria (min. N trades, the challenger max drawdown).

## LLM: cost and return

A paid API makes sense only once a strategy with a measurable return exists. Until then the LLM cost should be close to zero.

- **The LLM is optional:** the core works without it. A missing limit or access breaks nothing.
- **A provider layer** with `base_url`, `model` and a key in the config (OpenAI-compatible API). A fallback chain: free, then cheap, paid only with consent. A usage counter and a daily limit in the DB.
- **Two tiers:** a cheap model for routine work, a stronger one only for code changes.
- **Free options to check:** Nemotron (NVIDIA credits), free models on OpenRouter, Gemini Flash (free tier), Groq, OpenCode/DeepSeek. Offers and limits change, and free tiers are sometimes used for training. Send nothing sensitive. The offers were not verified live.
- For reports the free limits are enough. Code development stays in sessions with a tool, without an autonomous loop burning tokens.
- Never send keys, `.env` or the wallet configuration. Treat token metadata as untrusted data.

## Proposed minimum (v1)

1. An experiment registry in the existing DB.
2. An evaluation harness with a sealed holdout and realistic costs.
3. Shadow Champion/Challenger.
4. One tabular model.
5. The LLM only for reports (free or cheap).
6. A decision on further autonomy only after results.

Parameters and models may deploy automatically within limits. Code changes to production initially go through a human or an enforced test pipeline.

## Open questions for the owner

- Does any strategy have a confirmed positive net result today?
- What monthly API budget is acceptable before a return appears?
- Which services on the server can be limited to free up RAM?
- When should stage 0 (a read-only audit of the repo and the server) be done?
