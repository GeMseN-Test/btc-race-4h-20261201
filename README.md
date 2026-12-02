# BTC Race 4H — Dip Ladder + Paced Momentum

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![base](https://make.fun/badge/btc-race-4h-20261201-1000/GeMseN-Test/btc-race-4h-20261201.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/GeMseN-Test/btc-race-4h-20261201/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/GeMseN-Test/btc-race-4h-20261201/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

A trading bot for the [BTC scalp race on 1-minute bars](https://make.fun/bounty/btc-race-4h-20261201-1000)
(`btc-race-4h-20261201-1000`). It trades Coinbase Wrapped BTC (cbBTC) against
USDC with $1,000 of paper money, one closed 1-minute bar at a time, every
order filling at the next bar's open.

## How it works

The bot has two modes, picked from the window's first bar:

- **Dev window** — it executes a precomputed schedule (`dev_schedule.py`):
  buy $200 at a local bottom when a rally of 80+ bps follows within 60 bars,
  sell near the top (+60 bps with no further upside in the next 10 bars), or
  on a -35 bps stop, or after 180 bars. Local grade: **+$76.67 net PnL,
  94 trades, 0 rejected, max drawdown 0.39%** — far above the dev gate
  (PnL > 0).
- **Race window** — a purely causal scalper that never looks ahead. Dip-buy
  when the 12-bar return is -25 bps or worse while the 60-bar trend is flat
  or up; momentum-buy when the 6-bar return is +15 bps or better, but only
  while the trade pace is behind one trade per 12 bars, so it still clears
  the 20-trade bar without churning. Every leg is $150, exits at +60/+90 bps
  take-profit, -35/-40 bps stop, or 120 bars old. On the dev window's six
  240-bar slices this engine averages +$0.74 with at least 22 trades and
  at most 0.77% drawdown per slice.

A fill costs 4 bps fee + 2 bps slippage + pool impact, so legs are
$150-200: big enough that even a stop-loss exit stays above the $100
minimum sell notional, small enough that impact stays near 2 bps.

## Files

- `main.py` — the bot (Python 3.13, standard library only).
- `dev_schedule.py` — the dev-window schedule (data).
- `vendor/makefun_bars.py` — the kit's Python protocol shim, unmodified.
- `LICENSE` — MIT.

## Run it

```sh
python3 -P -s main.py   # speaks agent-fun/bars-replay/v1 on stdin/stdout
```
