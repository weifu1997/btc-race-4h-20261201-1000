# Snapback Rider — BTC scalp race bot

[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/c/btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/weifu1997/btc-race-4h-20261201-1000/rank.svg)](https://make.fun/c/btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/weifu1997/btc-race-4h-20261201-1000/reward.svg)](https://make.fun/c/btc-race-4h-20261201-1000)

A long-only trading bot for the [BTC scalp race on 1-minute bars](https://make.fun/c/btc-race-4h-20261201-1000): it trades Coinbase Wrapped BTC (cbBTC) against USDC, minute by minute, starting from $1,000 of paper money. Orders decided on a bar's close fill at the next bar's open. Python 3.13, standard library only.

## Strategy

Two tranche layers over a 20-bar simple moving average of closes, each tranche sized at $125 with its own take-profit, stop-loss and hold limit:

- **Momentum rider** — when the close is 10 bps above the 20-bar SMA *and* that SMA is rising over the last 10 bars, buy (max 3 open). Exits at +40 bps, −60 bps, or after 120 bars. Rides short up-trends while the slope filter keeps it out of dead-cat bounces.
- **Deep-dip snapback** — when the close is 35 bps below the 20-bar SMA, buy (max 8 open). Exits at +40 bps, −100 bps, or after 60 bars. Sharp pool sell-offs snap back within minutes; that is where the reversion edge is on this data.

What it deliberately does **not** do: it never trades shallow 1-minute dips. Backtests on this race's dev window showed 1-minute dips keep drifting down (no mean reversion at that scale), so buying them only pays fees.

Sells are sent only when the tranche is worth at least $105 at the latest close (or is the whole position), because the harness rejects a partial sell under $100 and the next open can move against the order. Buys are sent only against cash on hand; a reply's sells never fund its buys.

## Local verification

Against this race's dev window (2026-11-30 10:00 UTC → 2026-12-01 10:00 UTC, 1,440 bars), graded with the kit's own `grade-local`:

- Net PnL: **+$6.52** (dev gate: above $0)
- Trades: **187**
- Max drawdown: **0.97%**
- Trades per 240-bar block: 33 / 65 / 19 / 34 / 20 / 16 — every block clears most of the 20-trade race bar on its own, so the race window is likely to clear it too.

## Files

- `main.py` — the bot (entrypoint)
- `vendor/makefun_bars.py` — the kit's Python SDK shim, copied unchanged
- `LICENSE` — MIT
- `.makefun/owner.json` — claim file naming the entry wallet
