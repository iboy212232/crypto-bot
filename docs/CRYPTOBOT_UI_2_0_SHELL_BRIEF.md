# CryptoBot UI 2.0 – Shell + Dense Tables (Phase A)

**For OpenCode.** Scope is deliberately small: restyle the existing WebGUI into a dark, Axiom-inspired terminal layout using **data the bot already exposes**. Scanner event capture, charts, wallets and copy-trading pages are Phase B and are NOT part of this task (see `CRYPTOBOT_UI_2_0_AND_WALLET_COPY_TRADING_ROADMAP.md`).

Do not copy Axiom branding, assets or code. Create a distinct CryptoBot look.

## Hard rules

1. FREE ONLY. No paid APIs, services or dependencies. No external JS/CSS frameworks; vanilla HTML/CSS/JS inside the existing GUI. Google Fonts links are optional; use a system-font fallback.
2. PAPER/DEMO only. Do not touch `LIVE_MODE`, signing, swaps, copy-trading execution or `.env`.
3. Do not change strategy, ML, risk, sizing or execution logic.
4. No fabricated data. Every value comes from the existing `/api/state` payload. If a field is missing, show `Unknown` or `n/a`, never `0`.
5. Keep all existing endpoints and behavior compatible (`/api/state`, `/api/setup`, `/api/start`, `/api/stop`, `/api/watchlist`).
6. Never expose secrets in JSON or HTML. Do not delete or migrate any database.
7. No broad refactors. Keep changes inside the GUI code unless a tiny read-only field is needed.

## Step 0 – Audit first (report before editing)

Read the repo, do not trust this document's paths. Check `git status` and the current branch, and run existing tests (record baseline failures). Then report:

- How the GUI is served and rendered (`gui/app.py` embedded HTML? templates? JS structure?).
- The exact `/api/state` schema: which fields exist for balance, PnL, positions, trades, active pairs, logs, wallet watchlist, bot status.
- Which UI sections in the current page map to which fields.
- Which target panels below have no backing data (they stay `Unknown`/empty states in this phase).

## Target layout (desktop first)

- **Left sidebar, 56px, icons only** with `aria-label`s: Overview, Scanner, Positions/Trades, Wallets, Copy Trading, Security/Risk, Logs, Settings. In Phase A only Overview, Logs and Settings need real content. Others may show a clear "Coming in Phase B" empty state, or be hidden.
- **Top bar, 44px:** product name, `PAPER / DEMO` badge, running/stopped badge, uptime, last scan age, provider status (only if the data exists), global search input (client-side filter over the visible tables is enough).
- **Portfolio strip (6 stat cards):** equity, daily PnL, realized PnL, unrealized PnL, open positions, win rate with sample size `(n=…)`.
- **Main grid, 3 columns:** Active Pairs / Scanner-like table (span 2), Open Positions, Recent Trades, Event/Log stream. On widths below 900px the grid becomes one column, with no clipped tables (wrap tables in `overflow-x:auto`).
- The raw bot log moves into a compact stream card or a collapsible bottom drawer. Keep the existing wallet import box on a Wallets view or a side drawer.

## Visual spec

| Token | Value |
|---|---|
| Page bg | `#0b0d12` |
| Sidebar / top bar | `#0e1118` |
| Card bg | `#11141b`, border `#1d2230`, radius 10px |
| Text / muted | `#e6e9ef` / `#8b93a5` |
| Accent | `#5b8cff` (active nav `#1a2340` / `#93b4ff`) |
| Up / down | `#4ade80` / `#f87171` (always with a `+`/`-` sign, never color alone) |
| Font | Inter, system-ui fallback; numbers in JetBrains Mono / monospace with `font-variant-numeric: tabular-nums` |
| Base size | 12px; table rows ~30px; sticky table headers |

Badges are pill-shaped, 10px bold: green PASS/TARGET/SHORTLISTED, red FAIL/STOP/REJECTED, yellow UNKNOWN/BLOCKED/PAPER, blue ENTERED/strategy, grey neutral. **UNKNOWN is visually distinct from PASS and FAIL.** Right-align numeric columns. Use real `<table>`, `<button>`, `<input>` + labels (no clickable divs), and keep text contrast at 4.5:1 or better.

## Table conventions

- Trades: time, token, strategy (badge), PnL %, PnL USD, exit reason (badge).
- Positions: token, strategy, size, entry, PnL %, PnL USD.
- Active pairs: token, age, liquidity, volume, status. Only columns the payload actually provides.
- Empty state: one muted line ("No open positions"). Loading and stale states are labelled; stale data is never shown as fresh.

## Implementation order (small steps, run tests after each)

1. Add the CSS tokens and the shell (sidebar, top bar, grid) around the existing content; confirm the existing JS still renders.
2. Convert stat cards into the portfolio strip.
3. Restyle trades, positions and pairs tables (dense rows, badges, signed colored PnL).
4. Move logs into the stream card or drawer; add the client-side search filter.
5. Responsive pass (below 900px) and keyboard focus styles.

## Acceptance criteria

- [ ] Layout shows sidebar, top bar, portfolio strip and a multi-column dense grid on desktop; stacked and unclipped on mobile.
- [ ] Mode badge shows PAPER/DEMO; bot start/stop and setup still work.
- [ ] All numbers match the pre-change values for the same `/api/state` response.
- [ ] Missing data renders as `Unknown`/`n/a`, never zero.
- [ ] No console errors; no new network requests except optional font CSS.
- [ ] Existing tests pass; add a GUI test only if `ml/tests/test_gui.py` already covers rendering.
- [ ] No secrets in HTML or JSON; no DB, `.env` or trading logic changes.

## Final report must include

Files changed; the Phase 0 audit; which panels remain `Unknown` pending Phase B; tests run and results; confirmation that PAPER/DEMO stayed active and no transaction was signed or sent.
