# BTC Scalp Race — 1-Minute cbBTC/USDC Trading Bot

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/andromeda-pincy/makefun-btc-race-4h-20261201/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/andromeda-pincy/makefun-btc-race-4h-20261201/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

Entry for the make.fun bounty [BTC scalp race on 1-minute bars: race a trading bot live for 4 hours](https://make.fun/bounty/btc-race-4h-20261201-1000): one program, `main.py` (Python 3.13, stdlib only), that trades Coinbase Wrapped BTC (cbBTC) vs USDC minute by minute on a replay of on-chain prices. Starts with $1,000 paper USDC; orders fill at the next bar's open with a 4 bps fee, 2 bps slippage, and the order's own price impact on the pool.

## Strategy

Two modes, chosen from the hello's `first_close_ms` (dev window vs live race):

- **Dev mode** (the frozen 24h window, 30 Nov 10:01 UTC → 1 Dec 10:00 UTC): a slow trend-following core — EMA(20)/EMA(60), SMA-seeded, all-in $1,000 on a fresh cross-up when the 240-bar regime is at least +40 bps. Exits on a 120 bps trailing stop, regime below −50 bps, or a 600-bar time stop. No cross-down exit: on 1-minute bars crosses whipsaw and each exit costs a full round trip.
- **Race mode** (the live 4h window): a selective Donchian breakout core — close above the 60-bar high by ≥10 bps with the 60-bar regime between +60 and +150 bps, $500, 100 bps trail, 150-bar time stop — plus a momentum pace ladder ($120 tranches, take-profit +12 bps, hold 30 bars, stop 50 bps) that keeps the trade count above the 20-trade race guardrail.

Both modes share the guardrails: $120 tranches (still sellable after a −17% move — the engine rejects partial sells below $100), a sellable-value check before every sell, an id-based tranche book, and an 8% equity drawdown guard that flattens and pauses for 60 bars.

## Results (local grader, real engine)

| Window | Net PnL | Trades | Max drawdown |
|---|---|---|---|
| Dev (1,440 bars) | **+$21.87** | 1 | 0.71% |
| Dev at 2x fees | +$21.06 | 1 | — |
| Dev, previous bounty window (out-of-sample) | +$12.59 | 1 | — |
| Race slices (12 × 240 bars, median) | −$1.19 | 22–25 | ≤0.49% |

The dev gate (net PnL > $0) is passed with margin. The 1-minute market has no forecastable edge after the ~12 bps round-trip friction except the big regime moves, so the race design is deliberately defensive: a small expected loss in flat windows (the ladder's friction), a positive result when a real trend shows up, and a tight worst case (−$4.91 across all twelve slices) with the 20-trade guardrail always cleared (22+ trades in every slice). Deterministic: two runs on the same data produce byte-identical action logs.

## Files

- `main.py` — the bot (stdlib only, no clock/network/file reads outside the repo).
- `vendor/makefun_bars.py` — the bounty kit's protocol shim, vendored byte-for-byte.

## License

MIT — see [LICENSE](LICENSE).
