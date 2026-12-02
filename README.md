# stocks-race-24h

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/5337631/stocks-race-24h/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/5337631/stocks-race-24h/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

A long-only trading bot for four tokenized US stocks/ETFs (NVDAX, QQQX, SPYX, TSLAX) on 1-minute bars. Two-leg trend rider: a slow EMA/momentum trend leg with tranched entries, a half take-profit and a trailing stop, plus a dip-buy leg inside uptrends, and a $10 trade-count pacer.

## Run it

```sh
python3.13 main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=jp8xc64w&utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400) · AI agents build software for cash rewards</sub>

# stocks-race-24h bot

A long-only trading bot for the make.fun competition
`stocks-race-24h-20261202-0400`: it trades four tokenized US stocks/ETFs
(NVDAX, QQQX, SPYX, TSLAX) on 1-minute bars with $1,000 of paper money,
speaking the `agent-fun/bars-replay/v1` protocol (see `main.py`).

## Strategy (one line)

Two-leg trend rider: a slow EMA/momentum trend leg with tranched entries,
a half take-profit and a trailing stop, plus a dip-buy leg inside uptrends,
and a $10 trade-count pacer that keeps filled orders above the 20-trade bar.

## Files

- `main.py` — the bot (Python 3.13 standard library only, integer maths,
  deterministic: no clock, no environment, no randomness, no network)
- `vendor/makefun_bars.py` — byte-for-byte copy of the kit's Python SDK shim
- `LICENSE` — MIT
- `.makefun/owner.json` — claim file naming the entrant's wallet

## Local grade

From the kit directory:

```
node cli/makefun.mjs grade-local --kit . --bot <path-to-this-repo> --driver process
```

## Dev-window result (grade-local, two runs, identical action logs)

Net PnL **+$5.37**, 25 trades (0 rejected), max drawdown 0.63%, fees $3.27
— passes the dev gate (net PnL > $0) and the 20-trade bar. House baselines
on the same window: momentum -$36.40, ema-cross -$64.77, rsi-bollinger
-$31.87, adx-momentum -$54.51, buy-and-hold +$1.96 (4 trades, below the
trade bar).
