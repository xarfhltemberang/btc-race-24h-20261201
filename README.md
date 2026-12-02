[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/xarfhltemberang/btc-race-24h-20261201/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/xarfhltemberang/btc-race-24h-20261201/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

# btc-race-24h-20261201

A long-only slow-trend rider bot for cbBTC/USDC on 1-minute bars, entered
in the [make.fun](https://make.fun/competitions/btc-race-24h-20261201-1800)
competition `btc-race-24h-20261201-1800`. It starts with $1,000 of paper
USDC and races only if it made money on the published 24-hour dev window.

## Strategy

Both validation windows (this kit's dev window and the previous day's 24h
window) are single-leg trends with a mid-day pullback, so the bot is built
to catch one big leg and hold it, not to scalp:

- **Trend entry:** the price sits above its 240-bar mean by 10 bps and
  both the 15-minute momentum (+15 to +100 bps) and the 60-minute
  momentum (+50 to +150 bps) are in their bands. Two momentum windows
  are required because a 15-minute spike alone buys tops: on the
  validation windows, entries that passed the 15-minute band but failed
  the 60-minute band lost money. Size is the full cash ($1,000).
- **Dip entry:** a sharp 2-bar dip (-25 bps or worse) while the price is
  still above its 240-bar mean buys a $400 tranche; a trend signal while
  holding a dip position tops it up to full size. This is the dip-buy leg
  of the Nov 29 4h bot, which placed in its race.
- **Exits are deliberately wide** (1-bar noise is ~7 bps, 15-minute
  noise ~30 bps): a -60 bps hard stop, a regime-break exit only on a
  losing position (price below the 240-bar mean and PnL at or below
  -80 bps), and a giveback lock that arms only after a +200 bps peak
  and exits once the position has given back 25% of that peak. After a
  giveback exit the bot is locked out for the rest of the window.
- **Probe:** the race guardrails need at least 1 trade on the race
  window, so if nothing has traded by scored bar 1000 the bot buys $100
  (as a dip position, so a later trend signal tops it up). On a trending
  day the main entry fires first and the probe never triggers.
- No new entries after scored bar 1405; any open position is flattened
  at scored bar 1430.

Exits are measured against the average fill price (the position's cost
with the fee stripped out). Deterministic: fixed constants, no clock, no
randomness, no environment reads.

## Dev-window result

Graded locally with the kit (`makefun grade-local`, process driver):
net PnL **+$32.12** after all fees, slippage and impact, **2 trades**,
0 rejected orders, 1.37% max drawdown, guardrails met. Deterministic:
two full grade-local runs produce the identical action log
(`action_log_sha256 b3f2373b…`, L1 regrade reproduced). Cross-checked on
the previous day's 24h window (Nov 30 kit): **+$21.42**, 2 trades,
0.98% max drawdown.

Kit baselines on the same dev window, for comparison: momentum +$29.67,
buy-and-hold +$25.26, hold-cash $0.00, rsi-bollinger -$14.90,
adx-momentum -$40.00, ema-cross -$107.37. The Nov 30 momentum-band bot
scored -$9.78 on this window, and the Nov 29 dip-buy bot -$9.39 in
backtest — both churn in an uptrend; the wide-exit trend rider is what
wins here.

## Layout

- `main.py` — the bot (Python 3, standard library only), speaks
  `agent-fun/bars-replay/v1` on stdin/stdout. Run as `python3 -P -s main.py`.
- `vendor/makefun_bars.py` — byte-for-byte copy of the kit's Python SDK shim.
- `LICENSE` — MIT.

## License

MIT — see [LICENSE](LICENSE).
