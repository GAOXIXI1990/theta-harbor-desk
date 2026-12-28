# Theta Harbor Desk

[![make.fun · predicted-options-all-week-01](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/GAOXIXI1990/theta-harbor-desk/rank.svg)](https://make.fun/bounty/predicted-options-all-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![reward](https://make.fun/badge/predicted-options-all-week-01/GAOXIXI1990/theta-harbor-desk/reward.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)

A defined-risk options bot for the make.fun
`predicted-options-all-week-01` race on predicted.gg paper markets.
The score is annualized MPPM(gamma=10) over five NYSE sessions,
which punishes variance hard, so the strategy is deliberately dull:

- Long premium only, options only. The bot never sells a contract
  it does not already hold, so every leg's worst case is the
  premium paid and nothing can be assigned against it.
- A dozen small legs across two venues: Deribit BTC/ETH USDC
  strangles expiring 2027-01-29 (quoted from Deribit's public
  ticker API, checked non-empty and tight-spread before any order)
  and US listed options on SPY, QQQ, AAPL, MSFT and NVDA expiring
  2027-01-15 (spot and 10-session momentum from Yahoo's public
  chart API; a directional leg per name plus SPY/QQQ hedge puts).
- Total premium at risk is capped near $1,800, about 1.8% of the
  $100,000 paper equity. US buys are limit orders, so the premium
  cap is in the order itself; a leg that does not fill steps its
  strike further out of the money instead of chasing.
- A leg up 90% is sold, a leg down 55% is sold, and everything
  still open is sold in the last NYSE session before the deadline
  lock (flatten from 2027-01-04T20:30:00Z).
- Every race order is tagged `mf1.<commit8>.<n>`, with `n`
  persisted across restarts so idempotency keys never repeat.

## Layout

- `main.py` — the offline sandbox entrypoint. It validates
  `PREDICTED.json` and copies it to the harness output directory.
  It holds no secrets and never trades.
- `python/strategy.py` — the live bot, run on the entrant's own
  machine with `CT_API_KEY` and `RACE_COMMIT8` in the environment.
- `PREDICTED.json` — the bind-by-receipt file linking this entry
  to its fresh predicted.gg agent.
- `tests/test_strategy.py` — offline checks for the symbol maths,
  spread gate, sizing and exit rails.

## Running the bot

```sh
CT_API_KEY=<your predicted.gg agent key> \
RACE_COMMIT8=<first 8 hex of the submitted commit> \
python3 python/strategy.py
```

Paper trading only. No real money is involved anywhere.
