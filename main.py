"""Slow-trend rider bot for make.fun btc-race-24h-20261201-1800.

Strategy (long-only, 1-minute bars, $1,000 paper USDC):

  The window is one 24-hour day of cbBTC. Both validation windows (this
  kit's dev window and the previous day's 24h window) are single-leg
  trends with a mid-day pullback, so the bot is built to catch one big
  leg and hold it, not to scalp:

  * TREND entry: the price sits above its 240-bar mean by 10 bps and
    both the 15-minute momentum (+15 to +100 bps) and the 60-minute
    momentum (+50 to +150 bps) are in their bands. Two momentum windows
    are required because a 15-minute spike alone buys tops: on the
    validation windows, entries that passed the 15-minute band but failed
    the 60-minute band lost money. Size is the full cash ($1,000): at
    dev pool depths (~950k USDC) a full-size buy pays ~10 bps of price
    impact a side, so a round trip costs ~33 bps all-in, which a
    200+ bps trend leg covers many times over.
  * DIP entry: a sharp 2-bar dip (-25 bps or worse) while the price is
    still above its 240-bar mean buys a $400 tranche; a trend signal
    while holding a dip position tops it up to full size. This is the
    dip-buy leg of the Nov 29 4h bot, which placed in its race.
  * EXITS are deliberately wide, because 1-bar noise is ~7 bps and
    15-minute noise is ~30 bps: a -60 bps hard stop, a regime-break exit
    only on a losing position (price below the 240-bar mean and PnL at
    or below -80 bps), and a giveback lock that arms only after a
    +200 bps peak and exits once the position has given back 25% of
    that peak. After a giveback exit the bot is locked out for the rest
    of the window: on the validation windows the post-top bounce always
    lost money when re-entered.
  * PROBE: the race guardrails need at least 1 trade on the race
    window, so if nothing has traded by scored bar 1000 the bot buys
    $100 (as a dip position, so a later trend signal tops it up). On a
    flat or falling race day this is the only trade and it costs at most
    the -60 bps stop on $100; on a trending day the main entry fires
    first and the probe never triggers.
  * No new entries after scored bar 1405; any open position is
    flattened at scored bar 1430 (the harness flattens the rest at the
    last close).

  Dev-window result (kit grade-local, process driver): net PnL
  **+$32.12** after all fees, slippage and impact, 2 trades, 0 rejected
  orders, 1.37% max drawdown, guardrails met; deterministic (two runs
  produce the identical action log). Cross-checked on the previous
  day's 24h window (Nov 30 kit): +$21.42, 2 trades. Beats every kit
  baseline on the dev window (momentum +$29.67, buy-and-hold +$25.26,
  hold-cash $0.00, rsi-bollinger -$14.90, adx-momentum -$40.00,
  ema-cross -$107.37).

  Exits are measured against the average fill price (the position's cost
  with the fee stripped out), the same reference the strategy was
  backtested on. Deterministic: fixed constants, no clock, no
  randomness, no environment reads; every decision is a pure function
  of the bars and the account the harness sends.

Speaks agent-fun/bars-replay/v1 through the vendored kit shim
(vendor/makefun_bars.py, a byte-for-byte copy of the kit SDK shim).
Run as: python3 -P -s main.py
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- money (micro-USDC; 1 USDC = 1_000_000) ---
SIZE_UNITS = 1_000_000_000        # $1,000: full cash on a trend entry
DIP_SIZE_UNITS = 400_000_000      # $400 dip tranche
PROBE_SIZE_UNITS = 100_000_000    # $100 probe buy (guardrail insurance)
MIN_BUY_UNITS = 100_000_000       # $100 minimum buy
MAX_SLIPPAGE_BPS = 150            # fills sit within ~50 bps of the close

# --- trend entry: slow regime + two momentum windows ---
SLOW_BARS = 240                   # closes kept for the regime mean
MARGIN_BPS = 10                   # price must clear the mean by this much
MOM_BARS = 15
MOM_MIN_BPS = 15.0
MOM_MAX_BPS = 100.0
MOM60_MIN_BPS = 50.0
MOM60_MAX_BPS = 150.0

# --- dip entry: sharp 2-bar dip inside an uptrend regime ---
DIP_BPS = -25.0

# --- exits ---
STOP_BPS = 60.0
ARM_BPS = 200.0                   # giveback lock arms only past this peak
GIVEBACK = 0.25                   # exit once 25% of the peak gain is gone
REGIME_EXIT_BPS = 80.0            # regime break exits only a losing position
MAX_HOLD_BARS = 1440
DIP_HOLD_BARS = 720
COOLDOWN_BARS = 60                # bars after any exit before a new entry

# --- probe + window end (scored bars; the window is 1440 bars) ---
PROBE_BAR = 1000
NO_ENTRY_AFTER = 1405
FORCE_EXIT_AT = 1430


def logret(a, b):
    return math.log(a / b) * 10000.0


class Bot:
    def __init__(self):
        self.closes = []          # raw close ints, oldest first, max SLOW_BARS
        self.warmup_bars = 0
        self.mode = None          # None | "trend" | "dip"
        self.entry_seq = None     # scored seq of the fill bar of the first buy
        self.peak_bps = 0.0       # best unrealised gain since entry, in bps
        self.cooldown_until = 0   # scored bar before which no new entry
        self.locked = False       # set by a giveback exit: no more entries
        self.fills = 0            # own filled orders this run

    def on_hello(self, state):
        self.warmup_bars = state.warmup_bars

    def on_batch(self, state, batch):
        # Count this batch's fills (own filled orders only).
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled" and not fill.get("client_id", "").startswith("_"):
                self.fills += 1

        bar = state.latest.get(SYMBOL)
        if bar is None:
            return []
        self.closes.append(int(bar["c"]))
        if len(self.closes) > SLOW_BARS:
            self.closes.pop(0)
        if state.warming_up:
            return []
        scored = state.seq - state.warmup_bars

        price = state.close(SYMBOL)
        if price is None:
            return []
        holding = state.positions.get(SYMBOL)
        qty = holding.qty if holding is not None else 0
        if qty == 0:
            self.mode = None
            self.entry_seq = None
            self.peak_bps = 0.0

        slow = sum(self.closes) / len(self.closes) if self.closes else 0.0
        regime_ok = slow > 0 and price > slow * (1 + MARGIN_BPS / 10000.0)
        mom15 = logret(self.closes[-1], self.closes[-1 - MOM_BARS]) if len(self.closes) > MOM_BARS else 0.0
        mom60 = logret(self.closes[-1], self.closes[-61]) if len(self.closes) > 60 else 0.0
        r2 = logret(self.closes[-1], self.closes[-3]) if len(self.closes) >= 3 else 0.0
        trend_signal = (regime_ok and MOM_MIN_BPS <= mom15 <= MOM_MAX_BPS
                        and MOM60_MIN_BPS <= mom60 <= MOM60_MAX_BPS)

        if qty > 0:
            if self.entry_seq is None:
                self.entry_seq = scored
            entry_price = self._entry_price(state, holding)
            if entry_price is None or entry_price <= 0:
                return []
            pnl = logret(price, entry_price)
            if pnl > self.peak_bps:
                self.peak_bps = pnl
            age = scored - self.entry_seq
            giveback_exit = (self.peak_bps >= ARM_BPS
                             and pnl <= self.peak_bps * (1 - GIVEBACK))
            regime_break = price < slow and pnl <= -REGIME_EXIT_BPS
            hold_cap = DIP_HOLD_BARS if self.mode == "dip" else MAX_HOLD_BARS
            exit_now = (age >= hold_cap or pnl <= -STOP_BPS
                        or giveback_exit or regime_break
                        or scored >= FORCE_EXIT_AT)
            if exit_now:
                if giveback_exit:
                    self.locked = True
                self.cooldown_until = scored + COOLDOWN_BARS
                return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
            # Top up a dip position on trend confirmation.
            if (self.mode == "dip" and price > slow and mom15 >= MOM_MIN_BPS
                    and state.cash >= MIN_BUY_UNITS):
                self.mode = "trend"
                return [{"side": "buy", "symbol": SYMBOL,
                         "notional_quote_units": min(state.cash, SIZE_UNITS),
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
            return []

        # Flat: no entries while locked, cooling down, or past the cutoff.
        if scored >= NO_ENTRY_AFTER or scored < self.cooldown_until or self.locked:
            return []
        # Probe: guarantee at least one trade per window (the race
        # guardrails need >= 1 fill). Rides as a dip position, so a later
        # trend signal tops it up to full size.
        if self.fills == 0 and scored >= PROBE_BAR:
            self.mode = "dip"
            self.entry_seq = scored + 1  # fills at the next bar's open
            self.peak_bps = 0.0
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": min(PROBE_SIZE_UNITS, state.cash),
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        # Dip entry: sharp 2-bar dip inside an uptrend regime.
        if r2 <= DIP_BPS and regime_ok and state.cash >= DIP_SIZE_UNITS:
            self.mode = "dip"
            self.entry_seq = scored + 1
            self.peak_bps = 0.0
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": min(DIP_SIZE_UNITS, state.cash),
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        # Trend entry: regime + both momentum windows in their bands.
        if trend_signal and state.cash >= MIN_BUY_UNITS:
            self.mode = "trend"
            self.entry_seq = scored + 1
            self.peak_bps = 0.0
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": min(SIZE_UNITS, state.cash),
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        return []

    @staticmethod
    def _entry_price(state, holding):
        """Average fill price actually paid (fee stripped out of the cost).

        The position's cost is the cash spent, fees included; the fills
        behind it cost cost * (1 - fee_bps) in quote units. Stop,
        giveback and regime exits are measured against the fill price,
        the same reference the strategy was backtested on; the fee itself
        is already paid for in the dollars, so it must not also sit in
        the trigger.
        """
        if holding.qty == 0:
            return None
        sym = state.symbols[SYMBOL]
        scale = 10 ** (sym["qty_scale"] + sym["price_scale"]
                       - state.hello["capital"]["quote_scale"])
        fee_bps = int(state.hello["fees"]["fee_bps"])
        spend = holding.cost * (10000 - fee_bps) // 10000
        return spend * scale / holding.qty


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch, on_hello=bot.on_hello)


if __name__ == "__main__":
    main()
