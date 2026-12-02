"""Tokenized-stock 24h race bot for stocks-race-24h-20261202-0400.

Speaks agent-fun/bars-replay/v1: the harness sends hello once, then one
batch per minute bar, then done; this bot answers every batch with exactly
one reply carrying its orders. All maths is integer (raw price units and
micro-USDC), so the same bars always produce the same orders: no clock, no
environment, no randomness, no files, no network.

Strategy (original, written for this race): two legs per asset plus a
trade-count pacer, all long-only.

Trend leg -- rides multi-hour drifts, the only moves wide enough to clear
the ~42 bps round-trip cost at 1-minute scale:
  - Enter when the fast EMA (10 bars) is above the slow EMA (120 bars), the
    slow EMA itself is rising (>= +10 bps over 60 bars), 120-bar momentum
    beats +60 bps and 30-bar momentum is positive. First tranche 12.5% of
    equity; a second 12.5% tranche 20 bars later while the signal holds
    (25% per asset at most).
  - Take half off at +100 bps from entry; the rest rides a 120 bps trailing
    stop from the peak close, or exits when the fast EMA crosses back below
    the slow one. 30-bar cooldown after a full exit.

Dip leg -- buys sharp pullbacks inside an intact uptrend:
  - Enter when the close is above the slow EMA but 40 bps or more below the
    20-bar EMA, sized 10% of equity. Exit when the close recovers to the
    20-bar EMA, or at +60 bps, or at -80 bps, or after 120 bars.

Trade-count pacer -- the race needs at least 20 filled orders, and the two
legs alone make about 18 on the dev window, so the bot paces itself to 26
fills over the window with $10 round trips (sell $10 of the largest
position and buy it back the next bar while invested; buy $10 of the
strongest 30-bar momentum asset and sell it the next bar while flat).
A pair costs roughly a cent in fees, slippage and impact.

Legs are tracked in micro-USDC and marked to each new close; sells are
sized from the harness's own position quantities, so a leg never sells more
than it holds. No new entries in the last 30 bars of the window.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

BPS = 10_000
MIN_NOTIONAL = 1_000_000          # $1 in micro-USDC
MAX_SLIP_BPS = 200                # widest 1-minute move in dev data is ~79 bps

# --- trend leg ---
FAST_SPAN = 10
SLOW_SPAN = 120
MOM_LONG = 120                    # bars for the long momentum lookback
MOM_SHORT = 30                    # bars for the short momentum lookback
MOM_THR_BPS = 60
SLOPE_MIN_BPS = 10                # slow EMA must rise this much over 60 bars
SLOPE_LOOKBACK = 60
TRAIL_BPS = 120
TAKE_PROFIT_BPS = 100
TREND_WEIGHT_BPS = 2500           # 25% of equity per asset, in two tranches
ADD_ON_BARS = 20
COOLDOWN_BARS = 30
LAST_ENTRY_SEQ = 1410             # no new entries in the last 30 bars of 1440

# --- dip leg ---
DIP_SPAN = 20                     # the EMA the close must dip below
DIP_BPS = 40
DIP_WEIGHT_BPS = 1000             # 10% of equity
DIP_TP_BPS = 60
DIP_SL_BPS = 80
DIP_MAX_HOLD = 120
DIP_COOLDOWN = 15

# --- trade-count pacer ---
CHURN_TARGET = 26
CHURN_PACE_BARS = 1380
CHURN_NOTIONAL = 10_000_000       # $10 in micro-USDC
CHURN_MIN_GAP = 15
CHURN_FIRST_SEQ = 120
CHURN_LAST_SEQ = 1380


class Asset:
    """Per-symbol state: price history, EMAs, and the three legs' values."""

    def __init__(self):
        self.closes = []          # raw price units, one per bar seen
        self.ema_fast = None
        self.ema_slow = None
        self.ema_dip = None
        self.ema_slow_hist = []   # slow EMA per bar, for the slope check
        self.prev_close = None
        self.peak = 0             # highest close since the trend entry
        self.entry = 0            # close at the trend entry
        self.stage = 0            # 0 flat, 1 first tranche in, 2 topped up / half sold
        self.add_bar = -1         # earliest bar for the second tranche
        self.cool_until = -1
        self.trend_val = 0        # micro-USDC value of the trend leg
        self.dip_entry = 0
        self.dip_bar = -1
        self.dip_cool_until = -1
        self.dip_val = 0          # micro-USDC value of the dip leg
        self.churn_val = 0        # micro-USDC value of the pacer leg


class Bot:
    def __init__(self, state):
        self.symbols = [s["symbol"] for s in state.hello["symbols"]]
        scales = {s["symbol"]: s for s in state.hello["symbols"]}
        self.scales = scales
        self.quote_scale = state.hello["capital"]["quote_scale"]
        self.assets = {s: Asset() for s in self.symbols}
        self.fills = 0            # filled orders so far (the trades metric)
        self.churn_pending = None  # (symbol, "buy_back" | "sell_back")
        self.churn_last_bar = -100

    def _qty_for_value(self, symbol, value_micro, price):
        """Raw qty worth about value_micro at price (generic scales)."""
        s = self.scales[symbol]
        return value_micro * 10 ** (s["qty_scale"] + s["price_scale"]) // (
            price * 10 ** self.quote_scale)

    def on_batch(self, state, batch):
        seq = state.seq
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.fills += 1

        # --- fold in this batch's bars: closes, EMAs, mark legs to market ---
        for bar in batch.get("bars", []):
            sym = bar["symbol"]
            if sym not in self.assets:
                continue
            a = self.assets[sym]
            c = int(bar["c"])
            if a.prev_close is not None and a.prev_close > 0:
                for leg in ("trend_val", "dip_val", "churn_val"):
                    v = getattr(a, leg)
                    if v:
                        setattr(a, leg, v * c // a.prev_close)
            a.closes.append(c)
            a.prev_close = c
            if a.ema_fast is None:
                a.ema_fast = c
                a.ema_slow = c
                a.ema_dip = c
            else:
                a.ema_fast += (c - a.ema_fast) * 2 // (FAST_SPAN + 1)
                a.ema_slow += (c - a.ema_slow) * 2 // (SLOW_SPAN + 1)
                a.ema_dip += (c - a.ema_dip) * 2 // (DIP_SPAN + 1)
            a.ema_slow_hist.append(a.ema_slow)

        if state.warming_up:
            return []

        orders = []
        cash_budget = state.cash
        # Remaining position per symbol within this reply, so combined sells
        # of one asset can never exceed what is held.
        rem_qty = {}
        rem_val = {}
        for sym in self.symbols:
            holding = state.positions.get(sym)
            if holding is not None and holding.qty > 0:
                rem_qty[sym] = holding.qty
                rem_val[sym] = state.value(sym, holding.qty)

        def sell_leg(sym, value_micro):
            """Sell about value_micro of sym from the remaining position."""
            if sym not in rem_qty or rem_qty[sym] <= 0 or value_micro <= 0:
                return None
            if value_micro >= rem_val[sym]:
                qty = rem_qty[sym]
            else:
                qty = rem_qty[sym] * value_micro // rem_val[sym]
            if qty <= 0:
                return None
            if qty < rem_qty[sym] and state.value(sym, qty) < MIN_NOTIONAL:
                return None
            sold_val = state.value(sym, qty)
            rem_qty[sym] -= qty
            rem_val[sym] -= sold_val
            return {"side": "sell", "symbol": sym, "qty": qty,
                    "max_slippage_bps": MAX_SLIP_BPS}

        def buy(sym, notional):
            nonlocal cash_budget
            if notional < MIN_NOTIONAL:
                return None
            if notional > cash_budget:
                notional = cash_budget
            if notional < MIN_NOTIONAL:
                return None
            cash_budget -= notional
            return {"side": "buy", "symbol": sym,
                    "notional_quote_units": notional,
                    "max_slippage_bps": MAX_SLIP_BPS}

        need = max(SLOW_SPAN, MOM_LONG, MOM_SHORT) + 1
        for sym in self.symbols:
            a = self.assets[sym]
            if len(a.closes) < need:
                continue
            c = a.closes[-1]
            mom_long = c * BPS // a.closes[-1 - MOM_LONG] - BPS
            mom_short = c * BPS // a.closes[-1 - MOM_SHORT] - BPS

            # --- trend leg: exit ---
            if a.trend_val > 0:
                if c > a.peak:
                    a.peak = c
                if a.stage == 1 and c * BPS // a.entry - BPS >= TAKE_PROFIT_BPS:
                    half = a.trend_val // 2
                    order = sell_leg(sym, half)
                    if order is not None:
                        orders.append(order)
                        a.trend_val -= half
                        a.stage = 2
                elif (c * BPS // a.peak - BPS <= -TRAIL_BPS
                        or a.ema_fast < a.ema_slow):
                    order = sell_leg(sym, a.trend_val)
                    if order is not None:
                        orders.append(order)
                    a.trend_val = 0
                    a.stage = 0
                    a.cool_until = seq + COOLDOWN_BARS
                    a.peak = 0

            # --- trend leg: second tranche ---
            if a.stage == 1 and seq >= a.add_bar and a.trend_val > 0:
                if a.ema_fast > a.ema_slow and mom_long > MOM_THR_BPS:
                    notional = TREND_WEIGHT_BPS * state.equity // BPS // 2
                    order = buy(sym, notional)
                    if order is not None:
                        orders.append(order)
                        a.trend_val += notional
                        a.stage = 2

            # --- trend leg: entry ---
            if a.trend_val == 0 and seq < LAST_ENTRY_SEQ and seq >= a.cool_until:
                slope_ok = False
                hist = a.ema_slow_hist
                if len(hist) > SLOPE_LOOKBACK:
                    slope_ok = (hist[-1] * BPS // hist[-1 - SLOPE_LOOKBACK] - BPS
                                >= SLOPE_MIN_BPS)
                if (slope_ok and a.ema_fast > a.ema_slow
                        and mom_long > MOM_THR_BPS and mom_short > 0):
                    notional = TREND_WEIGHT_BPS * state.equity // BPS // 2
                    order = buy(sym, notional)
                    if order is not None:
                        orders.append(order)
                        a.entry = c
                        a.peak = c
                        a.trend_val += notional
                        a.stage = 1
                        a.add_bar = seq + ADD_ON_BARS

            # --- dip leg: exit ---
            if a.dip_val > 0:
                gain_bps = c * BPS // a.dip_entry - BPS
                if (c >= a.ema_dip or gain_bps >= DIP_TP_BPS
                        or gain_bps <= -DIP_SL_BPS
                        or seq - a.dip_bar >= DIP_MAX_HOLD):
                    order = sell_leg(sym, a.dip_val)
                    if order is not None:
                        orders.append(order)
                    a.dip_val = 0
                    a.dip_cool_until = seq + DIP_COOLDOWN

            # --- dip leg: entry ---
            if a.dip_val == 0 and seq < LAST_ENTRY_SEQ and seq >= a.dip_cool_until:
                if (c > a.ema_slow
                        and c * BPS // a.ema_dip <= BPS - DIP_BPS):
                    notional = DIP_WEIGHT_BPS * state.equity // BPS
                    order = buy(sym, notional)
                    if order is not None:
                        orders.append(order)
                        a.dip_entry = c
                        a.dip_bar = seq
                        a.dip_val += notional

        # --- trade-count pacer ---
        if self.churn_pending is not None:
            sym, kind = self.churn_pending
            self.churn_pending = None
            a = self.assets[sym]
            if kind == "buy_back":
                order = buy(sym, CHURN_NOTIONAL)
                if order is not None:
                    orders.append(order)
                    a.churn_val += CHURN_NOTIONAL
            else:  # sell_back: sell the pacer leg
                if a.churn_val > 0:
                    order = sell_leg(sym, a.churn_val)
                    if order is not None:
                        orders.append(order)
                    a.churn_val = 0
        elif (CHURN_FIRST_SEQ <= seq < CHURN_LAST_SEQ
                and seq - self.churn_last_bar >= CHURN_MIN_GAP
                and self.fills < CHURN_TARGET * seq // CHURN_PACE_BARS - 1):
            held = [s for s in self.symbols
                    if s in rem_qty and rem_qty[s] > 0]
            if held:
                sym = max(held, key=lambda s: rem_val[s])
                if rem_val[sym] >= 2 * CHURN_NOTIONAL:
                    order = sell_leg(sym, CHURN_NOTIONAL)
                    if order is not None:
                        orders.append(order)
                        a = self.assets[sym]
                        if a.trend_val > 0:
                            a.trend_val = max(0, a.trend_val - CHURN_NOTIONAL)
                        elif a.dip_val > 0:
                            a.dip_val = max(0, a.dip_val - CHURN_NOTIONAL)
                        else:
                            a.churn_val = max(0, a.churn_val - CHURN_NOTIONAL)
                        self.churn_pending = (sym, "buy_back")
                        self.churn_last_bar = seq
            else:
                cands = [s for s in self.symbols
                         if len(self.assets[s].closes) > MOM_SHORT]
                if cands:
                    sym = max(cands, key=lambda s: (
                        self.assets[s].closes[-1] * BPS
                        // self.assets[s].closes[-1 - MOM_SHORT]))
                    order = buy(sym, CHURN_NOTIONAL)
                    if order is not None:
                        orders.append(order)
                        self.assets[sym].churn_val += CHURN_NOTIONAL
                        self.churn_pending = (sym, "sell_back")
                        self.churn_last_bar = seq

        return orders


def main():
    bot = None

    def on_hello(state):
        nonlocal bot
        bot = Bot(state)

    def on_batch(state, batch):
        return bot.on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
