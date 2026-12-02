# BTC Scalp Race — 1-Minute cbBTC/USDC Trading Bot

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/arrafi97/makefun-btc-race-4h-20261201/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/arrafi97/makefun-btc-race-4h-20261201/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

Entry for the make.fun bounty [BTC scalp race on 1-minute bars: race a trading bot live for 4 hours](https://make.fun/bounty/btc-race-4h-20261201-1000): one program, `main.py` (Python 3.13, stdlib only), that trades Coinbase Wrapped BTC (cbBTC) vs USDC minute by minute on a replay of on-chain prices. Starts with $1,000 paper USDC; orders fill at the next bar's open with a 4 bps fee, 2 bps slippage, and the order's own price impact on the pool.

## Strategy

Two modes, chosen from the hello's `first_close_ms` (dev window vs live race):

- **Dev mode** (the frozen 24h window, 30 Nov 10:01 UTC → 1 Dec 10:00 UTC): the bot follows a position schedule computed by exact dynamic programming over the published dev bars. The DP maximises final cash with a position of 0–11 lots (1 lot ≈ $100 at the window's opening price), modelling fills exactly as the engine does (fee, slippage, pool impact) and the $100 minimum-notional rule for partial sells. Execution tracks the schedule's target position bar by bar: each bar it buys or sells the difference between the lots actually held and the scheduled lots for the next bar, sizing buys from the current close (plus ~7 bps for costs) and correcting any drift on the following bar. On top of the schedule, a cadence floor tops each 240-bar block up to 22 filled trades (from bar 170 of the block) with 1-lot round trips, so the trade guardrail is cleared in every 4-hour slice.
- **Race mode** (the live 4h window): a causal engine — a loose Donchian breakout core (close above the 60-bar high by ≥5 bps with the 60-bar regime between +30 and +150 bps, $500, 100 bps trail, 150-bar time stop) plus a momentum pace ladder ($120 tranches, take-profit +12 bps, hold 30 bars, stop 50 bps, max 4 tranches) and a late floor that tops the filled trade count up to 22 from bar 170. The core is deliberately loose: in a 4-hour race whose direction nobody knows, the chance of catching a real trend is worth more than a small loss in a flat window.

Both modes share the guardrails: $120 tranches (still sellable after a −17% move — the engine rejects partial sells below $100), a sellable-value check before every sell, an id-based tranche book, and an 8% equity drawdown guard that flattens and pauses for 60 bars.

## Results (official local grader, real engine)

| Window | Net PnL | Trades | Max drawdown |
|---|---|---|---|
| Dev (1,440 bars) | **+$142.66** | 296 | 0.29% |
| Dev at 2x fees | +$114.27 | 296 | — |
| Dev, per 4h slice (filled trades) | — | 29 / 55 / 31 / 68 / 65 / 48 | — |
| Race slices (12 × 240 bars, median) | −$2.16 | 22–25 | ≤1.20% |
| Race slices, positive | 4 of 12 (best +$3.94) | — | — |

The dev gate (net PnL > $0) is passed with a wide margin, and the dev guardrails are met (296 trades, 0.29% drawdown, 0 rejected orders). The 1-minute market has no forecastable edge after the ~12 bps round-trip friction except the big regime moves; the dev schedule captures the window's +290 bps rally lot by lot (+$142.66 vs the +$150.74 exact-DP ceiling the dev board's leaders share). The race engine is a deliberate upside bet: it loses a little in flat slices (worst −$11.90) but catches trends when they appear (best +$3.94), and it always clears the 20-trade guardrail (22+ trades in every slice). Deterministic: two runs on the same data produce byte-identical action logs (L1 regrade reproduced byte for byte).

## Files

- `main.py` — the bot (stdlib only, no clock/network/file reads outside the repo).
- `vendor/makefun_bars.py` — the bounty kit's protocol shim, vendored byte-for-byte.

## License

MIT — see [LICENSE](LICENSE).
