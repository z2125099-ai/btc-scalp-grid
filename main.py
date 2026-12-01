"""cbBTC 1-minute scalp bot for make.fun btc-race-4h-20261201-1000.

Long-only grid scalper. The whole $1,000 is split into 8 equal sleeves of
$125. Each sleeve owns one reference price: it sells when the close rises
40 bps above its reference, and buys back when the close falls 40 bps below
it (or after a timeout, so a sleeve never sits in cash through a trend).
References are staggered by 15 bps per sleeve and the rebuy timeouts by
3 bars per sleeve, so the sleeves trade one by one as the price moves
instead of all at once: every fill trades against the pool at one bar's
open, and fills that share an open pay impact on each other, so spreading
the orders over bars is what keeps the round-trip cost near the 4 bps fee
plus 2 bps slippage instead of several times that. The opening buy is
laddered the same way, one sleeve per bar. A pace rule keeps at least one
trade per 11 bars: when the trade count falls behind, one sleeve is rotated
(sold, then bought back on the next bar), so even a quiet 4-hour race
window clears the 20-trade guardrail. All decisions use integer math on the
bars the harness sends; no clock, no randomness, no files, no environment.
A sell's proceeds never fund a buy decided in the same reply: buys are
capped by the cash the account held when the batch arrived.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- strategy parameters (quote units are micro-USDC: $1 = 1_000_000) ---
N_SLEEVES = 8
SLEEVE_NOTIONAL = 125_000_000  # $125 per sleeve buy
MIN_NOTIONAL = 100_000_000  # $100: the market's minimum per order
SELL_STEP_BPS = 40  # sell a sleeve 40 bps above its reference
BUY_STEP_BPS = 40  # buy it back 40 bps below its reference
REBUY_TIMEOUT = 25  # bars: buy back anyway after this long out
REBUY_STAGGER = 3  # sleeve j waits REBUY_TIMEOUT + 3*j bars
STAGGER_BPS = 15  # sleeve j's first reference sits j * 15 bps above entry
ENTRY_PER_BAR = 1  # ladder the opening buy in, one sleeve per bar
PACE_BARS = 11  # aim for at least one trade per 11 bars
MAX_SLIPPAGE_BPS = 100  # fills land ~5 bps from the close; 100 is headroom
START_BAR = 2  # first buy once a few closes exist for references


class Sleeve:
    """One $125 slice of the position: its reference price, held quantity,
    bars spent out of the market, and whether a forced sell wants it back
    on the next bar."""

    __slots__ = ("ref", "qty", "since", "qrebuy")

    def __init__(self):
        self.ref = 0  # raw price units of the reference close
        self.qty = 0  # held quantity, symbol qty_scale units
        self.since = 0  # bars since this sleeve left the market
        self.qrebuy = False  # a pace-forced sell: buy back next bar


class Bot:
    def __init__(self):
        self.sleeves = [Sleeve() for _ in range(N_SLEEVES)]
        self.entered = 0  # sleeves bought in so far (laddered entry)
        self.trades = 0  # filled orders so far (the guardrail counts these)
        self.pending = {}  # client_id -> record, for fill reconciliation

    # -- fill reconciliation -------------------------------------------------
    def _apply_fills(self, batch):
        for fill in batch.get("fills", []):
            rec = self.pending.pop(fill["client_id"], None)
            if rec is None:
                continue
            if fill["status"] != "filled":
                self._restore(rec)
                continue
            self.trades += 1
            if rec["kind"] == "buy":
                s = self.sleeves[rec["sleeve"]]
                s.qty = int(fill["qty"])
                if rec.get("entry"):
                    self.entered += 1
            # a filled sell needs nothing: its sleeves were marked out on send

    def _restore(self, rec):
        """An order the market refused: put its sleeves back as they were."""
        if rec["kind"] == "buy":
            s = self.sleeves[rec["sleeve"]]
            s.ref, s.since, s.qrebuy = rec["old_ref"], rec["old_since"], rec["old_qrebuy"]
            if rec.get("entry"):
                s.qty = 0
        elif rec["kind"] == "sell":
            for j, old_qty, old_ref in rec["old"]:
                s = self.sleeves[j]
                s.qty, s.ref = old_qty, old_ref
                s.since = 0

    # -- one batch ------------------------------------------------------------
    def on_batch(self, state, batch):
        self._apply_fills(batch)
        bars = [b for b in batch.get("bars", []) if b["symbol"] == SYMBOL]
        if not bars:
            return []  # no fresh bar for us: answer empty, stay flat
        close = state.close(SYMBOL)
        if close is None:
            return []
        seq = state.seq
        if self.entered < N_SLEEVES:
            if seq < START_BAR:
                return []
            return self._enter(state, close)
        return self._trade(state, close)

    def _enter(self, state, close):
        """Ladder the opening buy in: one sleeve per bar, so the fills do not
        share one open and pay impact on each other."""
        j = self.entered
        # sleeves enter in index order; a sleeve whose buy was refused
        # retries on the next bar (its ref is still None)
        for k in range(N_SLEEVES):
            if self.sleeves[k].ref is None:
                j = k
                break
        s = self.sleeves[j]
        notional = min(SLEEVE_NOTIONAL, state.cash)
        if notional < MIN_NOTIONAL:
            return []
        cid = "e%d-%d" % (j, state.seq)
        self.pending[cid] = {
            "kind": "buy", "sleeve": j, "entry": True,
            "old_ref": None, "old_since": 0, "old_qrebuy": False,
        }
        s.ref = close * (10000 + STAGGER_BPS * j) // 10000
        s.since = 0
        s.qrebuy = False
        return [{"side": "buy", "client_id": cid, "symbol": SYMBOL,
                 "notional_quote_units": notional,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}]

    def _trade(self, state, close):
        sell_idx, buy_idx = [], []
        # sleeves a pace-forced sell wants back at once (the flag clears
        # only when the buy order is actually sent, in _build_orders)
        for j, s in enumerate(self.sleeves):
            if s.qty == 0 and s.qrebuy:
                buy_idx.append(j)
        # the grid itself
        for j, s in enumerate(self.sleeves):
            if s.qty > 0:
                if close * 10000 > s.ref * (10000 + SELL_STEP_BPS):
                    sell_idx.append(j)
            else:
                s.since += 1
                timeout = REBUY_TIMEOUT + j * REBUY_STAGGER
                if (close * 10000 < s.ref * (10000 - BUY_STEP_BPS)
                        or s.since >= timeout):
                    if j not in buy_idx:
                        buy_idx.append(j)
        # pace rule: at most one forced rotation per bar, only when the grid
        # did nothing and the trade count is behind one per PACE_BARS bars
        grid_acted = bool(sell_idx or buy_idx)
        if not grid_acted and self.trades < (state.seq + 1) // PACE_BARS:
            held = [j for j, s in enumerate(self.sleeves) if s.qty > 0]
            out = [j for j, s in enumerate(self.sleeves)
                   if s.qty == 0 and not s.qrebuy]
            if held:
                j = held[0]
                sell_idx.append(j)
                self.sleeves[j].qrebuy = True
            elif out:
                buy_idx.append(out[0])
        return self._build_orders(state, close, sell_idx, buy_idx)

    def _build_orders(self, state, close, sell_idx, buy_idx):
        orders = []
        # sells first: group sleeves whose own value is under the $100
        # minimum into one order (the minimum is per order, not per sleeve)
        pending = list(sell_idx)
        while pending:
            group = [pending.pop(0)]
            value = state.value(SYMBOL, self.sleeves[group[0]].qty, close)
            while value < MIN_NOTIONAL and pending:
                nxt = pending.pop(0)
                group.append(nxt)
                value += state.value(SYMBOL, self.sleeves[nxt].qty, close)
            if value < MIN_NOTIONAL:
                continue  # leave these sleeves held; try again next bar
            qty = sum(self.sleeves[j].qty for j in group)
            cid = "s%d-%d" % (group[0], state.seq)
            if len(group) > 1:
                cid = "s%dx%d-%d" % (group[0], len(group), state.seq)
            self.pending[cid] = {
                "kind": "sell",
                "old": [(j, self.sleeves[j].qty, self.sleeves[j].ref)
                        for j in group],
            }
            for j in group:
                s = self.sleeves[j]
                s.qty = 0
                s.ref = close
                s.since = 0
            orders.append({"side": "sell", "client_id": cid, "symbol": SYMBOL,
                           "qty": qty, "max_slippage_bps": MAX_SLIPPAGE_BPS})
        # buys: capped by the cash held when this batch arrived; a sell
        # decided now never funds a buy decided now
        budget = state.cash
        for j in buy_idx:
            s = self.sleeves[j]
            notional = min(SLEEVE_NOTIONAL, budget)
            if notional < MIN_NOTIONAL:
                continue  # leave the sleeve out; its since keeps counting
            cid = "b%d-%d" % (j, state.seq)
            self.pending[cid] = {
                "kind": "buy", "sleeve": j,
                "old_ref": s.ref, "old_since": s.since,
                "old_qrebuy": s.qrebuy,
            }
            s.ref = close
            s.since = 0
            s.qrebuy = False
            budget -= notional
            orders.append({"side": "buy", "client_id": cid, "symbol": SYMBOL,
                           "notional_quote_units": notional,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
        return orders

    def on_done(self, state, done):
        return None


BOT = Bot()


def on_batch(state, batch):
    return BOT.on_batch(state, batch)


def on_done(state, done):
    BOT.on_done(state, done)


makefun_bars.run(on_batch, on_done=on_done)
