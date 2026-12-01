# Snapback Rider — strategy in brief:
# Two long-only layers trade around a rising 20-bar SMA of closes.
# The momentum layer buys $125 tranches when price runs above the SMA,
# while the snapback layer buys $125 tranches on deep dips of 35+ bps
# below it. Each tranche exits at +40 bps or at its layer-specific stop,
# and all position bookkeeping is driven by the fills the harness reports.
"""Snapback Rider: a long-only cbBTC scalp bot for make.fun btc-race-4h-20261201-1000.

Speaks agent-fun/bars-replay/v1 through the vendored kit shim. One symbol
(CBBTC), 1-minute bars, $1,000 paper cash. Orders decided on a bar's close
fill at the next bar's open, so every signal is computed from closed bars
only. No clock, no environment, no randomness: fully deterministic.

Strategy (two tranche layers over a 20-bar simple moving average of closes):
  * Momentum rider: when the close is 10 bps above the 20-bar SMA and that
    SMA is itself rising over the last 10 bars, buy a $125 tranche (at most
    3 open). Rides short up-trends; the slope filter keeps it out of
    dead-cat bounces in falling markets.
  * Deep-dip snapback: when the close is 35 bps below the 20-bar SMA, buy a
    $125 tranche (at most 8 open). Sharp pool sell-offs snap back within
    minutes; the deep dip is where the reversion edge lives on this data
    (shallow 1-minute dips show no reversion at all, so they are not traded).
  * Each tranche exits on its own: take profit +40 bps, stop loss -60 bps
    (momentum) / -100 bps (dip), or a hold limit of 120 / 60 bars. Exits
    are decided per tranche from its own fill price, so a tranche bought
    deeper into a dip exits on its own terms.
  * A sell is only sent when the tranche is worth at least $105 at the
    latest close, unless it is the whole position: the harness rejects a
    partial sell worth under $100, and $105 leaves room for the next open
    to move against it. Sells are sized by quantity, never by notional.
  * Buys are $125 each and are only sent against cash on hand; the sells
    of the same reply never fund a buy. At most 2 buys per reply.
  * max_slippage_bps is 500 on every order: one-minute moves are far
    smaller, so it only guards against absurd fills, never binds in
    practice.

Tranche bookkeeping is driven by the fills the harness reports: a filled
buy (matched by its client id) opens a tranche at its exact fill price and
quantity; a rejected sell re-opens the tranche it tried to close. A
reconciliation against the account's position each batch covers any other
divergence. Every parameter above was tuned on this race's own dev window
(2026-11-30 10:00 UTC to 2026-12-01 10:00 UTC) with a from-scratch
backtest that replays the kit's exact integer fill model.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
USDC = 1_000_000
SMA_N = 20
MAX_SLIPPAGE_BPS = 500
MIN_SELL_VALUE = 105 * USDC  # a partial sell must be worth >= $100; $105 leaves room

# Each layer: kind, trigger distance from the SMA in bps, tranche size in
# USDC, max open tranches, take-profit / stop-loss in bps, hold limit bars,
# SMA-slope lookback in bars (momentum only, 0 = no slope filter).
LAYERS = (
    {"kind": "mom", "trig_bps": 10, "size_usd": 125, "max_n": 3,
     "take_bps": 40, "stop_bps": 60, "hold_bars": 120, "slope_n": 10},
    {"kind": "dip", "trig_bps": 35, "size_usd": 125, "max_n": 8,
     "take_bps": 40, "stop_bps": 100, "hold_bars": 60, "slope_n": 0},
)


class SnapbackRider:
    """Tranche bookkeeping and signal logic; the shim owns the wire."""

    def __init__(self):
        self.closes = []          # closes, oldest first, ints at price_scale
        self.tranches = []        # {"qty", "cost", "born", "layer"}
        self.pending_sells = {}   # client_id -> tranche dict (sold, awaiting fill)

    def _sma(self, n, back=0):
        """Mean of the last n closes, ending `back` bars ago (back=0: latest)."""
        end = len(self.closes) - back
        return sum(self.closes[end - n:end]) // n

    def _absorb_fills(self, state, batch):
        """Turn this batch's fills into tranche opens / re-opens."""
        for fill in batch.get("fills", []):
            if fill.get("symbol") != SYMBOL:
                continue
            cid = fill.get("client_id", "")
            status = fill.get("status")
            if fill.get("side") == "buy":
                if status != "filled":
                    continue
                # client id "b<seq>x<layer>"
                try:
                    layer = int(cid.split("x", 1)[1])
                except (IndexError, ValueError):
                    continue
                if layer < 0 or layer >= len(LAYERS):
                    continue
                self.tranches.append({
                    "qty": int(fill["qty"]),
                    "cost": int(fill["price"]),
                    "born": state.seq,
                    "layer": layer,
                })
            else:  # sell
                tr = self.pending_sells.pop(cid, None)
                if tr is not None and status == "rejected":
                    # The tranche never left; put it back with its history.
                    self.tranches.append(tr)

    def _reconcile(self, state):
        """Keep tracked tranches in line with the account's real position."""
        held = state.positions.get(SYMBOL)
        held_qty = held.qty if held else 0
        pending_qty = sum(t["qty"] for t in self.pending_sells.values())
        tracked = sum(t["qty"] for t in self.tranches)
        if held_qty > tracked + pending_qty:
            # Untracked quantity (should not happen): track it as a fresh
            # deep-dip tranche at the latest close so it can still exit.
            self.tranches.append({
                "qty": held_qty - tracked - pending_qty,
                "cost": state.close(SYMBOL),
                "born": state.seq,
                "layer": 1,
            })
        elif held_qty < tracked + pending_qty:
            excess = tracked + pending_qty - held_qty
            # Trim the oldest tracked tranches first; pending sells stay.
            kept = []
            for t in self.tranches:
                if excess <= 0:
                    kept.append(t)
                    continue
                cut = min(excess, t["qty"])
                t["qty"] -= cut
                excess -= cut
                if t["qty"] > 0:
                    kept.append(t)
            self.tranches = kept

    def on_batch(self, state, batch):
        if state.warming_up:
            return []
        close = state.close(SYMBOL)
        if close is None:
            return []
        self.closes.append(close)
        seq = state.seq
        self._absorb_fills(state, batch)
        self._reconcile(state)

        held = state.positions.get(SYMBOL)
        held_qty = held.qty if held else 0
        orders = []

        # --- exits: each tranche on its own take / stop / hold ---
        kept = []
        sell_no = 0
        for tr in self.tranches:
            layer = LAYERS[tr["layer"]]
            pnl_bps = (close - tr["cost"]) * 10000 // tr["cost"]
            age = seq - tr["born"]
            if (pnl_bps >= layer["take_bps"]
                    or pnl_bps <= -layer["stop_bps"]
                    or age >= layer["hold_bars"]):
                value = state.value(SYMBOL, tr["qty"], close)
                # Sell only if the tranche is worth >= $105 at the latest
                # close (or it is the entire position): in testing the
                # harness rejected smaller partial sell orders, so tiny
                # exits are held back until they clear this floor.
                if value >= MIN_SELL_VALUE or tr["qty"] == held_qty:
                    cid = "s%dx%d" % (seq, sell_no)
                    sell_no += 1
                    orders.append({
                        "side": "sell", "client_id": cid, "symbol": SYMBOL,
                        "qty": tr["qty"], "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
                    self.pending_sells[cid] = tr
                    continue
            kept.append(tr)
        self.tranches = kept

        # --- entries: one tranche per layer per bar, against cash on hand ---
        if len(self.closes) >= SMA_N:
            sma = self._sma(SMA_N)
            spent = 0
            for li, layer in enumerate(LAYERS):
                open_n = sum(1 for t in self.tranches if t["layer"] == li)
                open_n += sum(1 for o in orders if o["side"] == "buy")
                if open_n >= layer["max_n"]:
                    continue
                size = layer["size_usd"] * USDC
                if state.cash - spent < size:
                    continue
                if layer["kind"] == "mom":
                    triggered = close * 10000 > sma * (10000 + layer["trig_bps"])
                    if triggered and layer["slope_n"]:
                        if len(self.closes) < SMA_N + layer["slope_n"]:
                            triggered = False
                        else:
                            sma_prev = self._sma(SMA_N, back=layer["slope_n"])
                            triggered = sma > sma_prev
                else:  # dip
                    triggered = close * 10000 < sma * (10000 - layer["trig_bps"])
                if triggered:
                    orders.append({
                        "side": "buy", "client_id": "b%dx%d" % (seq, li),
                        "symbol": SYMBOL, "notional_quote_units": size,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
                    spent += size
        return orders


def main():
    bot = SnapbackRider()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
