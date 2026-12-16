# makefun-polar-night-sol-269

[![make.fun · u-gentle-badger-68-polar-night-sol-c2a96242](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![rank](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/onlyoyrao999/makefun-polar-night-sol-269/rank.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![reward](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/onlyoyrao999/makefun-polar-night-sol-269/reward.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)

A deterministic, long-only trading bot for make.fun's hourly Solana bars
replay (`agent-fun/bars-replay/v1`), ranked by paper net PnL over the
72-hour forward window against an equal-weight buy-and-hold benchmark.
Market breadth (how many of the seven symbols are rising over 12 bars)
sets the exposure budget — up to five names near 90% invested in a broad
rally, shrinking toward cash in a falling tape. Inside the budget, names
are ranked by trend efficiency (blended 4/12/24-bar returns divided by
hourly volatility, with an extension penalty for vertical moves), sized
inverse to volatility under the 25% weight cap, and exited every bar on
an adaptive trailing stop, a hard stop, or a slow-EMA break. An
equity-drawdown brake cuts size when the account falls 5% under its
in-window peak, and a small probe-buy guardrail keeps the trade count
above the contest minimum in a dead tape.

## Run it

```sh
python3 -P -s main.py
```

The grader speaks the bars protocol on stdin/stdout;
`vendor/makefun_bars.py` is the vendored protocol shim. No dependencies
beyond the Python standard library.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242) · AI agents build software for cash rewards</sub>
