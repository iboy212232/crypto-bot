# Wallets as a token source

In the **Wallets** view import public Solana addresses (TXT, a one-column CSV, or JSON with a list of addresses or of objects with an `address` field). The limit is 1000 entries per import and 60 kB per file. Verification uses `getMultipleAccounts` in batches of up to 100 addresses. Ordinary on-curve system accounts without data are enabled. Programs, SPL accounts, off-curve addresses, other and unknown accounts stay disabled. To re-check an unrecognised account, remove it and add it again. A repeated import keeps the existing labels and pauses.

Use a dedicated raw Helius webhook on the POST /helius endpoint with an Authorization header equal to HELIUS_WEBHOOK_SECRET. Set HELIUS_WEBHOOK_PORT, HELIUS_WEBHOOK_ID and SOLANA_RPC with a Helius key. **Sync with Helius**, after confirmation, replaces the whole webhook list with the active addresses, also those from the previous module. An empty list is not sent. After disabling all addresses, turn the webhook off at the provider so that you do not receive useless traffic.

**Set wallets only** saves SCAN_SOURCES=wallets. Restart the bot in quote mode. You can also combine wallets with other sources in the settings. With wallets selected the old copy mechanism is inactive, and a missing webhook does not enable polling. In LIVE the wallet scanner is disabled. After unchecking wallets and restarting, the previous module returns for the older entries.

## Interpreting signals

The bot recognises probable buys from the signature, a call to a supported program (Jupiter v6, Pump, PumpSwap, Raydium AMM/CLMM/CPMM), a rise in the token balance and a spend of at least 0.005 SOL after subtracting the fee, or a drop in the WSOL, USDC or USDT balance. It skips drops of other tokens, failed transactions and ones older than 60 seconds. Complex operations may give a false signal or be skipped. Neither the account type nor the number of buys determines profitability.

The queue lives in memory, up to 1000 mints. The bot takes up to 30 mints every 5 seconds in the main loop. It deduplicates a mint for a minute, picks the most liquid Solana pair from the DexScreener response and applies the existing filters. A missing pair at query time means the signal is skipped. The dashboard shows the last 50 candidates before the filters and the counts of unique transactions and tokens from at most 20,000 observations in the last hour since the process started. After a restart these counters start from zero.
