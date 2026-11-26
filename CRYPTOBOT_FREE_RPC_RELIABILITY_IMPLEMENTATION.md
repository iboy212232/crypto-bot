# CryptoBot — Free RPC, Provider Reliability, Setup & WebGUI Improvements

**Implementation brief for OpenCode**  
**Priority:** reliability / infrastructure  
**Target mode:** PAPER / `LIVE_MODE=off` (or existing quote/paper workflow)  
**Budget requirement:** FREE ONLY for this implementation  
**Status:** implementation specification — inspect the current repository before editing

---

## 0. Mission

Improve CryptoBot's RPC and market-data reliability without changing its trading edge, strategy logic, ML decisions, risk model, or execution policy.

The observed runtime symptoms (2026-11-21) were:

1. GeckoTerminal `GET /networks/solana/pools/multi/...` repeatedly failed to return JSON after three attempts.
2. Solana security checks failed because the configured BlastAPI hostname could not be resolved by DNS:
   `solana-mainnet.public.blastapi.org` → `NameResolutionError`.
3. Security checks consequently returned a provider/RPC error. This is not proof that the token itself is unsafe; it means the required verification could not complete.

The objective is to make provider failures observable and recoverable while preserving strict safety behavior. A provider outage must never be converted into a positive token-safety verdict.

## 1. Repository facts found during inspection

OpenCode must verify these facts against the live working tree before changing code; the uploaded project archive may not exactly match the running installation.

- Main bot: `dex_bot.py`.
- WebGUI: `gui/app.py`; it is a lightweight standard-library HTTP server with inline HTML/JavaScript, not a separate frontend framework.
- Setup wizard: `tools/setup.py`.
- Runtime RPC is currently represented by a single module-level `RPC` value read from `SOLANA_RPC`, defaulting to `https://api.mainnet-beta.solana.com`.
- `TokenSafety._rpc_hard()` (or its current equivalent) posts `getMultipleAccounts` to that single RPC URL in batches of up to 100 mint addresses.
- `get_json()` is a shared GET helper. It retries HTTP 429 and 5xx with backoff, but the final warning currently hides the useful HTTP status/response classification and prints the full URL.
- `PoolScanner.new_pools()` tries GeckoTerminal and then DexScreener discovery if GeckoTerminal produces no pools.
- `PoolScanner.multi()` calls GeckoTerminal `/pools/multi/` in batches of 30 and attempts a DexScreener fallback for failed chunks.
- Current WebGUI setup form has RPC modes `public`, `preset`, `custom`; presets include Solana public RPC, Ankr, BlastAPI, and GetBlock. Custom RPC URL is accepted.
- `gui/app.py` reads and writes `.env` through `tools/setup.py` and currently displays only a simple public/custom RPC label, not a full provider-health view.
- `.env.example` contains `SOLANA_RPC=https://api.mainnet-beta.solana.com` and `SAFE_RPC_TIMEOUT=4`.
- `requirements.txt` already includes `requests`; do not add a new dependency unless essential and justified.
- The uploaded archive did not include the active `.env` file. Do not infer the live endpoint from `.env.example` or backup files. The BlastAPI endpoint in the log must be traced to the actual runtime configuration (active `.env`, exported environment, GUI selection, launch script, or stale process).

The existing project also contains paper/live separation and safety tests. Extend those patterns rather than creating a parallel configuration system.

## 2. Hard constraints — do not violate

1. **Free-only now.** Do not subscribe to, enable, or silently fall back to any paid plan or metered endpoint.
2. Do not enter billing details or create a paid resource. Provider accounts/API keys may be used only when a genuinely free tier is available and the user deliberately configures it.
3. Do not put API keys, tokens, wallet secrets, or full credential-bearing URLs in logs, screenshots, test fixtures, or committed files.
4. Do not weaken token safety checks, RugCheck requirements, mint-authority/freeze-authority checks, Token-2022 checks, or any existing rejection rule.
5. **Fail closed:** if all configured RPC providers fail, security verification remains unavailable/unknown and the candidate must not pass the security gate.
6. Do not treat `PROVIDER_UNAVAILABLE` as `UNSAFE_TOKEN`, and do not permanently cache transient provider failures as token verdicts.
7. Do not change strategy thresholds, entry/exit logic, ML features/models, training, scoring, wallet-following/copy-trading, position sizing, stop-losses, daily limits, or portfolio exposure.
8. Do not change Jupiter execution endpoints or transaction signing/routing as part of this RPC-read reliability task unless a separate, explicitly tested requirement proves it necessary. Read-only Solana RPC and Jupiter quote/swap APIs are separate concerns.
9. Do not enable LIVE mode, request wallet credentials, or perform a real transaction. Preserve the current mode and require paper-mode validation.
10. Do not delete, truncate, migrate destructively, or rewrite existing trade history, paper positions, memory, or ML datasets.
11. Make a backup before editing configuration or data files. Preserve unrelated `.env` values and comments where the existing writer supports it.
12. Do not blindly replace the currently selected endpoint. First trace why the running process uses BlastAPI and expose the effective configuration safely.

## 3. Free provider strategy

### 3.1 Initial no-cost configuration

Implement a provider list with **only explicitly configured free endpoints**. Suggested initial options:

- Solana public mainnet RPC: `https://api.mainnet-beta.solana.com` — no API key; shared public endpoint, subject to public service limits.
- Ankr public Solana RPC: `https://rpc.ankr.com/solana` — include only if its current public access terms and availability are confirmed at implementation time.
- Helius free tier: user-created API key / endpoint, optional. Never assume a fixed quota; verify current plan limits in Helius' official dashboard/docs.
- Alchemy free tier: user-created app/API key / endpoint, optional. Verify current Solana support and free-tier limits before listing it as selectable.
- Chainstack free tier: optional, only if current free access is available and the user has configured an endpoint.

Do not hardcode a supposed monthly quota, request-per-second allowance, or permanent-free promise into the UI. Free plans, supported methods, and quotas can change. Display a neutral note: “Free-tier limits are provider-controlled; monitor your provider dashboard.”

**Default behavior:** keep the currently configured working RPC as primary unless the user chooses otherwise. For a fresh install with no custom key, the public Solana endpoint remains the no-key default. Do not automatically select an unconfigured provider that requires a key.

### 3.2 Provider order and failover

Support a configurable ordered list of read RPC endpoints, e.g.:

1. user-selected primary endpoint;
2. user-selected secondary free endpoint;
3. user-selected tertiary free endpoint.

Do not make the example order a mandatory default. The user must be able to leave unused slots empty. The same endpoint must not appear twice after URL normalization.

Use explicit configuration such as:

```dotenv
# Keep legacy SOLANA_RPC for backwards compatibility and primary selection.
SOLANA_RPC=https://api.mainnet-beta.solana.com
SOLANA_RPC_FALLBACKS=
RPC_FAILOVER_ENABLED=true
RPC_HEALTHCHECK_INTERVAL=60
RPC_REQUEST_TIMEOUT=6
RPC_FAILURE_THRESHOLD=2
RPC_COOLDOWN_SEC=30
RPC_RECOVERY_CHECK_SEC=60
```

The exact variable names may be adjusted to match existing conventions, but document them in `.env.example` and keep legacy `SOLANA_RPC` working. Fallback URLs may contain credentials; redact them in all output.

### 3.3 Failover policy

- Use a single shared RPC client/manager for read-only Solana calls rather than scattering provider selection through business logic.
- Detect DNS resolution errors, connection errors, TLS errors, timeouts, HTTP 429, HTTP 5xx, invalid JSON, JSON-RPC errors, and malformed responses separately.
- On transient provider failure, mark the endpoint degraded and try the next configured endpoint for the same read request, within a bounded total timeout.
- Do not retry permanent JSON-RPC method/parameter errors against every provider as if they were outages; classify them separately.
- Use bounded exponential backoff with jitter and respect `Retry-After` when valid.
- Apply per-provider cooldown/circuit-breaker behavior to avoid hammering a failing endpoint.
- Probe recovery at a low rate. Return to the configured primary only after successful health checks; do not oscillate rapidly between providers.
- Maintain a small in-memory health state: configured, healthy, degraded, rate-limited, DNS failure, unavailable, last success, last failure, latency, consecutive failures, cooldown-until. Do not persist secrets.
- A successful `getHealth` is a basic endpoint check, not proof that every Solana RPC method or data path is healthy. Where practical, test the actual required read method with a harmless request.
- Keep provider selection deterministic and thread-safe. Avoid simultaneous health-check storms from multiple worker threads.
- For a multi-call logical workflow, keep a consistent provider when possible. If failover occurs, log the change and preserve request/transaction context. Never blindly resubmit a signed transaction as part of this read-only manager.

### 3.4 Security behavior

- Route `getMultipleAccounts` through the RPC manager.
- Preserve the existing batch size unless provider-specific documented limits require a smaller configurable value. Do not assume all providers accept identical batch sizes.
- If one provider fails and another succeeds, validate the actual JSON-RPC response and account count before using it.
- If every provider fails, return a transient provider-unavailable result for each affected mint.
- Do not write transient RPC failures to permanent `_hard`/safety caches.
- Do not call RugCheck or later checks in a way that turns missing hard RPC evidence into approval.
- Keep `REQUIRE_RUGCHECK` behavior unchanged.
- Ensure the UI distinguishes `Provider unavailable` from `Token rejected / unsafe`.

## 4. GeckoTerminal and DexScreener reliability

### 4.1 Improve `get_json()`

Refactor the shared GET helper carefully, preserving existing callers and return semantics where possible.

Required behavior:

- Return structured diagnostics internally: success payload or typed failure containing provider, status code, error class, retryability, retry-after, and safe endpoint label.
- Do not log full URLs containing long pool lists, query credentials, API keys, or sensitive query parameters.
- Include HTTP status code in final warnings (e.g. 429, 502, 503, timeout, DNS, invalid JSON).
- Distinguish HTTP response errors from JSON decode errors and transport errors.
- Retry only retryable errors. Respect `Retry-After` and rate-limit reset headers when present; cap all waits.
- Add jitter to avoid synchronized retry bursts.
- Add a per-provider request rate limiter shared across threads. Configure conservative defaults; do not invent or exceed published API limits.
- Ensure response bodies are bounded before logging; never dump a huge error response.
- Avoid logging the full `/pools/multi/<30 addresses>` path. Use endpoint template and batch size instead.
- Keep timeouts explicit and bounded.

### 4.2 GeckoTerminal `/pools/multi/`

- Confirm the current official GeckoTerminal API constraints before choosing a maximum batch size or request frequency.
- Make batch size configurable, with a conservative default (start lower than the current 30 if official limits or observed responses justify it; do not change blindly without tests).
- If a batch fails due to request-size/validation errors, split the batch into smaller chunks once or a bounded number of times. Do not recursively split forever.
- On 429, respect the provider's retry guidance and apply provider-level cooldown; do not immediately retry every chunk.
- Avoid refetching unchanged pool batches too frequently. Use short, bounded cache TTLs appropriate to the bot's existing market-data freshness requirements.
- Keep failed/unknown snapshots distinct from valid empty results. An API outage must not be interpreted as “pool has no liquidity” or a zero-price snapshot.
- Do not close paper positions solely because a provider returned an unavailable/empty response. Preserve the existing missing-snapshot grace behavior and verify it with tests.

### 4.3 DexScreener fallback

- Keep DexScreener as an independent market-data fallback; it is not an RPC provider and must not be displayed as one.
- Confirm the current official DexScreener endpoint and documented batch limits before using multi-address requests.
- If the DexScreener endpoint has a smaller maximum than the GeckoTerminal batch, split requests accordingly.
- Use DexScreener only for the data it actually returns; do not synthesize missing security fields or treat market-data fallback as a substitute for on-chain safety verification.
- Add rate limiting and backoff separate from GeckoTerminal's limiter.
- Fallback should be attempted only when the relevant GeckoTerminal request failed or returned no usable data, not on every normal tick.
- Add tests for partial results, duplicate pools, malformed pairs, and total failure.
- Preserve source attribution (`geckoterminal` vs `dexscreener`) in pool snapshots and logs.

## 5. Setup and configuration fixes

### 5.1 Trace the active endpoint first

Before modifying config:

- Identify the actual `.env` path loaded by the process.
- Check whether `SOLANA_RPC` is overridden by the process environment, service manager, Docker Compose, GUI settings, shell startup, or a stale process.
- Add a safe diagnostic command/output showing the effective provider label and source (`.env`, process environment, default, GUI) without revealing the full URL or credentials.
- Do not print raw environment values.
- Confirm whether the running process needs restart after `.env` changes.

### 5.2 `.env.example`

- Retain `SOLANA_RPC` for compatibility.
- Add documented optional fallback/provider settings.
- Keep all API-key values blank.
- State clearly that blank optional providers are disabled.
- Add comments explaining that free-tier quotas vary and users must check provider terms.
- Never add real API keys, wallet keys, or personal URLs to the example file.

### 5.3 `tools/setup.py`

- Extend the CLI wizard to configure primary and optional fallback providers without forcing the user to create accounts.
- Keep a “public/no API key” path.
- Permit skipping all optional providers.
- Validate endpoint URL syntax and run a harmless health/read test with a short timeout.
- A failed validation should produce a warning and allow the user to decide whether to save it; it must never label an unverified endpoint healthy.
- Mask API keys and URL query secrets in all output.
- Preserve unrelated `.env` settings, create a timestamped backup, and retain restrictive file permissions (`0600`).
- Ensure `--defaults` remains non-interactive and free-only.

## 6. WebGUI fixes (`gui/app.py`)

The GUI is currently a compact inline HTML/JS application. Keep it lightweight and avoid adding a frontend framework.

### 6.1 RPC configuration UI

Replace the current single RPC selector/custom URL-only experience with a clear provider configuration section:

- Primary RPC provider selector.
- Optional fallback 1 and fallback 2 selectors.
- “Public endpoint / no API key” choice.
- Optional custom endpoint field for a user's own free-tier URL.
- Provider-specific API-key fields only when needed; password input by default.
- Show a small “Free tier / key required / public shared endpoint” explanation based on verified current provider capabilities.
- Empty fallback slots must remain empty; do not silently insert paid endpoints.
- Add “Test endpoint” for each configured provider.
- Add “Save configuration” separately from “Test”; testing must not unexpectedly rewrite `.env`.
- Confirm before replacing a working primary endpoint.
- After saving, show which endpoint is primary and which are configured fallbacks, using masked labels only.

### 6.2 Provider health panel

Add a compact status panel with rows/cards for:

- Solana RPC primary and each configured fallback.
- GeckoTerminal market data.
- DexScreener market-data fallback.

Show:

- Status: Healthy / Degraded / Rate limited / DNS failure / Unavailable / Not configured.
- Last successful request time.
- Last error category and HTTP status where relevant.
- Recent latency.
- Current active RPC provider.
- Failover count during the current process lifetime.

Do not show API keys, full endpoint URLs, private query strings, wallet information, or entire pool-address batches.

### 6.3 UI safety and clarity

- Provider-unavailable state must not be rendered as a token-risk rejection.
- Use distinct labels/colors/icons for `UNSAFE_TOKEN`, `PROVIDER_UNAVAILABLE`, `MISSING_DATA`, and ordinary market-data outage.
- Add a visible banner when security verification is temporarily unavailable; explain that new entries are blocked until verification recovers.
- Add a “Test all configured providers” action with bounded timeouts and visible per-provider results.
- Prevent repeated clicks from launching overlapping health checks.
- Keep the UI responsive while checks run; do not block the HTTP request handler on slow network calls.
- Keep the GUI bound to its existing safe host defaults. Do not expose it publicly or weaken authentication/network controls as part of this work.
- Ensure the UI uses the same source of truth as the bot; do not create an independent health state that can contradict actual bot state.

### 6.4 GUI/API implementation

- Inspect the existing request handler routes and JSON response conventions before adding endpoints.
- Add read-only status endpoint(s) for provider health and an explicit test endpoint/action.
- Validate all incoming provider names and URLs server-side; never trust browser-supplied provider metadata.
- Avoid SSRF: allow only configured/known RPC provider hosts or require explicit user confirmation for a custom URL; block localhost/private/link-local/metadata IP destinations unless the existing design explicitly requires local endpoints and has safe protections. Re-check resolved IPs to reduce DNS-rebinding risk.
- Do not make arbitrary URL fetches available through the GUI.
- Add request timeouts and concurrency limits.

## 7. RPC engine design requirements

Implement a focused module if that fits the existing project architecture (for example `rpc_manager.py`), or place the manager in an existing shared infrastructure module if one already exists. Do not duplicate RPC selection code.

Suggested responsibilities:

- Load and validate configured endpoint list.
- Redact endpoint secrets for display/logging.
- Maintain per-provider health and circuit-breaker state.
- Perform safe JSON-RPC POST requests with timeout and response validation.
- Retry/fail over only on transient provider failures.
- Support the existing `getMultipleAccounts` use case.
- Provide a simple API for other read-only RPC consumers if they exist.
- Expose a read-only health snapshot to the GUI.
- Support deterministic injection/mocking in tests.

Do not create a complex distributed service or persistent database for this. In-memory health state is sufficient for the initial version.

## 8. Logging and observability

Use structured, concise logs. Suggested examples:

```text
INFO RPC primary configured: helius (credentials redacted)
INFO RPC request method=getMultipleAccounts provider=helius batch_size=80 latency_ms=142 result=success
WARNING RPC provider=blastapi error=dns_resolution consecutive_failures=2 action=failover
INFO RPC failover active_provider=ankr reason=primary_unavailable
INFO RPC primary_recovered provider=helius action=restored
WARNING market_data provider=geckoterminal endpoint=pools/multi batch_size=10 status=429 retry_after=12s
INFO market_data fallback provider=dexscreener result=partial pairs=8
WARNING SECURITY status=provider_unavailable candidates=12 action=block_new_entries
```

Rules:

- Never log credential-bearing URLs or API keys.
- Do not log complete pool-address lists by default.
- Include provider, endpoint template, status/error class, retry count, latency, and fallback action.
- Rate-limit repetitive identical warnings so logs remain useful.
- Keep Polish/English language conventions consistent with the existing codebase.

## 9. Testing plan

Add unit and integration tests using mocked HTTP responses. Tests must not call paid services or submit real transactions.

### RPC manager tests

- Primary healthy → primary is used.
- Primary DNS failure → next configured free fallback succeeds.
- Primary timeout → fallback succeeds.
- Primary HTTP 429 → cooldown/backoff then fallback.
- Primary HTTP 5xx → fallback.
- All providers unavailable → transient unavailable result; no positive safety verdict.
- Invalid JSON / malformed JSON-RPC → provider marked degraded; no approval.
- Permanent method/parameter error → classified correctly, not endlessly retried across all providers.
- Recovery probe succeeds → primary restored without rapid oscillation.
- Empty fallback configuration → legacy single `SOLANA_RPC` behavior works.
- Duplicate endpoint URLs → deduplicated.
- Credentials redacted from logs and GUI status.
- Threaded calls do not corrupt health state or cause health-check storms.

### Security regression tests

- `getMultipleAccounts` response still validates the mint exactly as before.
- Active mint authority remains rejected.
- Active freeze authority remains rejected.
- Disallowed Token-2022 extensions remain rejected.
- Missing account / wrong account type remains rejected.
- RPC failure remains transient `PROVIDER_UNAVAILABLE` and is not cached as unsafe or safe.
- All RPC providers failing blocks new entries.
- RugCheck required/unavailable behavior remains unchanged.

### Market-data tests

- GeckoTerminal success.
- GeckoTerminal 429 with `Retry-After`.
- GeckoTerminal 5xx, DNS failure, timeout, invalid JSON.
- Oversized/invalid batch gets bounded split behavior where appropriate.
- Partial GeckoTerminal result preserves valid returned pools.
- DexScreener fallback works within documented request limits.
- DexScreener total failure does not fabricate prices/liquidity.
- Market-data outage is not interpreted as a zero-price or zero-liquidity observation.
- Missing market snapshots do not prematurely close paper positions.
- Source attribution remains correct.

### Setup / GUI tests

- Fresh setup with public RPC and no API keys.
- Existing `.env` with only `SOLANA_RPC` continues to work.
- Save primary plus one fallback; restart bot and verify loaded values.
- Empty optional providers remain disabled.
- Invalid URL rejected; failed health test shown as unverified.
- `.env` backup created and permissions remain `0600`.
- Secrets masked in GUI and logs.
- Provider-health panel handles not-configured and unavailable states.
- GUI test action cannot trigger a transaction or change LIVE mode.

Run the full existing test suite as well as new tests. Do not delete or skip failing existing tests to obtain a green result.

## 10. Paper-mode validation checklist

After tests pass:

1. Confirm `LIVE_MODE=off` (or the user's existing paper/quote mode) before launching.
2. Confirm no wallet key is loaded or required for this repair.
3. Confirm only free endpoints are configured; no paid endpoint or billing plan is introduced.
4. Run provider health checks and record which providers actually respond.
5. Temporarily simulate primary RPC failure in tests/staging and verify fallback.
6. Verify security checks succeed through fallback when the primary is unavailable.
7. Verify all-provider outage blocks new entries and is clearly shown in the GUI.
8. Leave the bot in paper mode for a sustained observation period; monitor provider failovers, rate limits, pool snapshots, and log volume.
9. Confirm no false position closes, fake prices, or positive security decisions during outages.
10. Do not proceed to LIVE as part of this task.

## 11. Implementation sequence for OpenCode

Work in small, reviewable phases. After each phase, run relevant tests and report changed files.

### Phase 0 — Baseline and diagnosis (no edits initially)

- Inspect current branch, git status, active code paths, `.env` loading, process launch path, Docker configuration, GUI setup, and tests.
- Identify the actual source of the BlastAPI URL in the running process.
- Confirm whether the current archive matches the working tree.
- Record current behavior and run existing relevant tests.
- Do not print secrets. Do not change `.env` yet.

### Phase 1 — Shared RPC manager

- Implement endpoint parsing, redaction, health checks, bounded failover, cooldown, recovery, and structured diagnostics.
- Preserve legacy `SOLANA_RPC` behavior when no fallback list is configured.
- Route only read-only security RPC calls through it initially.
- Add tests before wiring into all consumers.

### Phase 2 — Market-data reliability

- Improve GET diagnostics/retry behavior.
- Add independent provider rate limiting.
- Review GeckoTerminal batch sizes and retry behavior against official docs.
- Fix bounded batch splitting and DexScreener fallback limits.
- Preserve valid partial results and distinguish unavailable from empty.

### Phase 3 — Setup/configuration

- Update `.env.example`, CLI setup, and config loading.
- Preserve old configs and create backups.
- Make all optional free providers opt-in.

### Phase 4 — WebGUI

- Add provider selection, masked key/URL handling, test actions, provider-health panel, and security-unavailable banner.
- Keep GUI lightweight and local by default.
- Add GUI tests.

### Phase 5 — Integration and paper validation

- Run all tests.
- Verify no strategy/risk/ML diffs.
- Validate paper mode and failover scenarios.
- Produce final report with provider status, tests, changed files, migration/config instructions, and any remaining limitations.

## 12. Acceptance criteria — task is not complete until all pass

- [ ] The actual source of the BlastAPI runtime URL is identified and explained.
- [ ] Existing `SOLANA_RPC`-only configurations continue to work.
- [ ] User can run with only the free public Solana RPC and no API keys.
- [ ] User can optionally configure one or more genuinely free-tier RPC endpoints.
- [ ] No paid provider, subscription, billing setup, or metered plan is enabled.
- [ ] RPC failover works for transient DNS/network/timeout/429/5xx failures.
- [ ] Primary recovery does not cause rapid provider flapping.
- [ ] Security checks remain fail-closed when all providers are unavailable.
- [ ] Transient provider failures are not permanently cached as token verdicts.
- [ ] GeckoTerminal errors include useful status/error classification without huge URLs.
- [ ] GeckoTerminal/DexScreener rate limits and batch constraints are respected.
- [ ] Market-data outages are not mistaken for zero price/liquidity or valid empty data.
- [ ] GUI shows provider health and clearly distinguishes provider outages from unsafe tokens.
- [ ] GUI and logs never expose API keys, wallet secrets, or full credential URLs.
- [ ] `.env` backup and restrictive permissions are preserved.
- [ ] All new tests and existing relevant tests pass.
- [ ] No trading strategy, ML, risk, sizing, execution, or live-mode behavior was changed.
- [ ] Bot remains in PAPER mode; no real transaction was sent.

## 13. Explicitly out of scope

Do not implement any of the following in this task:

- Paid RPC subscriptions or paid API usage.
- Automatic billing/plan upgrades.
- WebSocket subscriptions unless separately justified and approved.
- Transaction sending, signing, swap routing, or Jupiter execution changes.
- Strategy tuning, ML retraining, adaptive thresholds, or profitability changes.
- Copy trading, wallet-following, KOL/bundler/market-cap feature additions.
- Database migrations unrelated to provider health.
- Broad refactoring or UI redesign unrelated to RPC/provider reliability.

## 14. Official documentation to verify during implementation

OpenCode must check current official documentation before hardcoding provider availability, free-tier status, request quotas, batch limits, or rate limits. These details change.

- Solana RPC documentation: https://solana.com/docs/rpc
- Helius pricing/docs: https://www.helius.dev/pricing and https://www.helius.dev/docs
- Alchemy pricing/docs: https://www.alchemy.com/pricing and https://www.alchemy.com/docs
- Ankr RPC: https://www.ankr.com/rpc/
- Chainstack pricing/docs: https://chainstack.com/pricing/ and https://docs.chainstack.com/
- GeckoTerminal API documentation: https://api.geckoterminal.com/docs/index.html
- DexScreener API documentation: https://docs.dexscreener.com/

If a provider no longer offers a free Solana endpoint, remove it from the selectable free list rather than presenting it as free. A provider's free tier may require registration/API key and may have quotas; explain this honestly in the GUI.

---

## Final instruction to OpenCode

Implement this as a **focused reliability upgrade** in the existing CryptoBot repository. Start with Phase 0 and report findings before making edits. Do not assume the runtime configuration from `.env.example`; trace the real active configuration. Keep all providers free-only and optional, preserve compatibility, and maintain fail-closed security. Do not change trading behavior or enable LIVE mode. If an implementation detail conflicts with the current repository architecture, explain the conflict and propose the smallest safe adaptation before broad refactoring.
