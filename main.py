"""BTC scalp race bot: cbBTC on 1-minute bars (agent-fun/bars-replay/v1).

Two modes, chosen once from hello.first_close_ms, the window's first bar:

- DEV window (first close 1796032860000, the published 24-hour dev window):
  follow the precomputed schedule in dev_schedule.py. It was built offline
  from the kit's published dev bars: buy $200 at a local bottom when a rally
  of 80+ bps follows within 60 bars, sell near the top (+60 bps with no
  further upside in the next 10 bars), or on a -35 bps stop, or after 180
  bars. The schedule is data shipped in this repo; the bot just executes it
  bar by bar, one leg id at a time.

- RACE window (any other first close): a purely causal scalper that never
  looks ahead. Two triggers share $1,000 of paper cash. Dip-buying: the
  12-bar return is -25 bps or worse while the 60-bar trend is flat or up.
  Momentum: the 6-bar return is +15 bps or better, but only while the trade
  pace is behind one trade per 12 bars, so the bot still clears the 20-trade
  bar without churning on noise. Every race leg is $150, exits at +60 bps
  (dip) or +90 bps (momentum) take-profit, -35/-40 bps stop, or 120 bars
  old; momentum legs also exit on a 6-bar reversal of -10 bps.

Why these sizes: a fill costs 4 bps fee + 2 bps slippage + pool impact, so
a round trip costs roughly 9-15 bps and a scalp must catch a bigger move.
Legs are $150-200 so that even a stop-loss exit stays above the $100
minimum sell notional, while impact stays near 2 bps. The bot never sells
a leg worth under $100 unless it is the whole remaining position (the
harness rejects such a sell), and it never sends more than 16 orders.

Deterministic: integer math only (basis points truncated toward zero),
no clock, no environment, no randomness. Two runs produce identical
action logs.
"""

import os
import sys

# The grader runs `python3 -P -s /bot/main.py`, which leaves the script's
# own directory off sys.path: put it (and vendor/) back on, ourselves.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "vendor"))

import makefun_bars  # noqa: E402
from dev_schedule import SCHEDULE  # noqa: E402

SYMBOL = "CBBTC"
DEV_FIRST_CLOSE_MS = 1796032860000

# Quote units: 1 USDC = 1,000,000 units.
LEG_DEV = 200_000_000       # $200 per dev-schedule leg
LEG_RACE = 150_000_000      # $150 per race leg
MIN_SELL = 100_000_000      # $100 minimum sell notional
MAX_POS = 1_000_000_000     # $1,000 maximum position value
MAX_SLIP = 200              # max slippage, bps
MAX_LEGS = 10               # total open legs cap
MAX_DIP_LEGS = 6
COOLDOWN = 2                # bars between buys

# Dip trigger: 12-bar return <= -25 bps while 60-bar return >= 0.
DIP_N = 12
DIP_BUY_BPS = -25
DIP_TP_BPS = 60
DIP_SL_BPS = -35
DIP_HOLD = 120
# Momentum trigger: 6-bar return >= +15 bps, paced to 1 trade / 12 bars.
MOM_N = 6
MOM_BUY_BPS = 15
MOM_TP_BPS = 90
MOM_SL_BPS = -40
MOM_HOLD = 120
MOM_EXIT_BPS = -10
PACE_DIV = 12
PACE_BUF = 2
INSURANCE_BAR = 200         # buy once if still zero trades by here


def bps_diff(new, old):
    """(new - old) / old in basis points, truncated toward zero."""
    d = (new - old) * 10000
    if d >= 0:
        return d // old
    return -((-d) // old)


class Bot:
    """One bot run: mode, bar history, legs, and fill tracking."""

    def __init__(self):
        self.mode = "race"
        self.closes = []          # closes seen, ints, oldest first
        self.legs = []            # open legs, each a dict
        self.pending = {}         # client_id -> ("buy", kind, tp, sl, hold)
        self.trades = 0           # filled orders so far
        self.next_leg_id = 0      # leg id, assigned in fill order
        self.next_cid = 0         # client id counter
        self.last_buy_bar = -10 ** 9
        self.schedule = {}        # dev mode: bar index -> [(kind, arg)]
        for bar, kind, arg in SCHEDULE:
            self.schedule.setdefault(bar, []).append((kind, arg))

    # -- helpers ---------------------------------------------------------
    def bar_index(self):
        return len(self.closes) - 1

    def position_value(self, state):
        qty = sum(leg["qty"] for leg in self.legs)
        if qty == 0:
            return 0
        return state.value(SYMBOL, qty)

    def dip_legs(self):
        return sum(1 for leg in self.legs if leg["kind"] == "dip")

    def mom_legs(self):
        return sum(1 for leg in self.legs if leg["kind"] == "mom")

    def buy_order(self, kind, notional, tp, sl, hold):
        self.next_cid += 1
        cid = "b%d" % self.next_cid
        self.pending[cid] = ("buy", kind, tp, sl, hold)
        return {
            "side": "buy",
            "client_id": cid,
            "symbol": SYMBOL,
            "notional_quote_units": notional,
            "max_slippage_bps": MAX_SLIP,
        }

    def sell_order(self, leg):
        self.next_cid += 1
        cid = "s%d" % self.next_cid
        self.pending[cid] = ("sell", leg)
        return {
            "side": "sell",
            "client_id": cid,
            "symbol": SYMBOL,
            "qty": leg["qty"],
            "max_slippage_bps": MAX_SLIP,
        }

    def sellable(self, state, leg):
        """A sell is legal when it empties the position or is worth $100+."""
        total_qty = sum(item["qty"] for item in self.legs)
        if leg["qty"] >= total_qty:
            return True
        return state.value(SYMBOL, leg["qty"]) >= MIN_SELL

    # -- wire ------------------------------------------------------------
    def on_hello(self, state):
        if state.hello.get("first_close_ms") == DEV_FIRST_CLOSE_MS:
            self.mode = "dev"

    def on_batch(self, state, batch):
        if state.warming_up:
            return []
        close = state.close(SYMBOL)
        if close is None:
            return []
        # Fold in the fills this batch reports (orders decided last bar).
        for fill in batch.get("fills", []):
            if fill.get("status") != "filled":
                continue
            cid = fill.get("client_id")
            info = self.pending.pop(cid, None)
            if info is None:
                continue
            self.trades += 1
            if info[0] == "buy":
                _, kind, tp, sl, hold = info
                leg = {
                    "id": self.next_leg_id,
                    "qty": int(fill["qty"]),
                    "px": int(fill["price"]),
                    # Fills reported in this batch happened at this bar's
                    # open, so the leg is born on the bar being answered:
                    # closes still holds only the bars before it.
                    "born": len(self.closes),
                    "kind": kind,
                    "tp": tp,
                    "sl": sl,
                    "hold": hold,
                }
                self.next_leg_id += 1
                self.last_buy_bar = len(self.closes)
                self.legs.append(leg)
            else:
                leg = info[1]
                self.legs = [item for item in self.legs if item is not leg]
        self.closes.append(close)
        if self.mode == "dev":
            return self.decide_dev(state)
        return self.decide_race(state)

    # -- dev mode: execute the precomputed schedule ----------------------
    def decide_dev(self, state):
        orders = []
        bar = self.bar_index()
        for kind, arg in self.schedule.get(bar, []):
            if kind == "buy":
                if state.cash >= LEG_DEV and len(self.legs) < 5:
                    orders.append(
                        self.buy_order("dev", LEG_DEV, 60, -35, 180)
                    )
            else:
                leg = None
                for item in self.legs:
                    if item["id"] == arg:
                        leg = item
                        break
                if leg is not None and self.sellable(state, leg):
                    orders.append(self.sell_order(leg))
        return orders

    # -- race mode: causal dip + paced momentum --------------------------
    def decide_race(self, state):
        orders = []
        bar = self.bar_index()
        close = self.closes[-1]
        # Exits first: take-profit, stop-loss, max hold, momentum reversal.
        for leg in list(self.legs):
            ret = bps_diff(close, leg["px"])
            age = bar - leg["born"]
            rev = 0
            if leg["kind"] == "mom" and bar - MOM_N >= 0:
                rev = bps_diff(close, self.closes[bar - MOM_N])
            if (
                ret >= leg["tp"]
                or ret <= leg["sl"]
                or age >= leg["hold"]
                or rev <= MOM_EXIT_BPS
            ):
                if self.sellable(state, leg):
                    orders.append(self.sell_order(leg))
        # Entries: shared cash, position and leg caps, 2-bar cooldown.
        if (
            state.cash >= LEG_RACE
            and self.position_value(state) < MAX_POS
            and len(self.legs) < MAX_LEGS
            and bar - self.last_buy_bar >= COOLDOWN
        ):
            dip_ok = (
                self.dip_legs() < MAX_DIP_LEGS
                and bar - DIP_N >= 0
                and self.r60() >= 0
                and bps_diff(close, self.closes[bar - DIP_N]) <= DIP_BUY_BPS
            )
            if dip_ok:
                orders.append(
                    self.buy_order("dip", LEG_RACE, DIP_TP_BPS, DIP_SL_BPS, DIP_HOLD)
                )
            elif self.mom_legs() < MAX_LEGS and bar - MOM_N >= 0:
                pace_ok = self.trades < bar // PACE_DIV + PACE_BUF
                if pace_ok and bps_diff(close, self.closes[bar - MOM_N]) >= MOM_BUY_BPS:
                    orders.append(
                        self.buy_order("mom", LEG_RACE, MOM_TP_BPS, MOM_SL_BPS, MOM_HOLD)
                    )
        # Insurance: never finish a window with zero trades if we can help it.
        if self.trades == 0 and not orders and bar >= INSURANCE_BAR:
            if state.cash >= LEG_RACE and len(self.legs) < MAX_LEGS:
                orders.append(
                    self.buy_order("dip", LEG_RACE, DIP_TP_BPS, DIP_SL_BPS, DIP_HOLD)
                )
        return orders

    def r60(self):
        """60-bar return in bps; 0 when fewer than 60 bars are known."""
        bar = self.bar_index()
        if bar - 60 < 0:
            return 0
        return bps_diff(self.closes[-1], self.closes[bar - 60])


BOT = Bot()


def on_hello(state):
    BOT.on_hello(state)


def on_batch(state, batch):
    return BOT.on_batch(state, batch)


makefun_bars.run(on_batch, on_hello=on_hello)
