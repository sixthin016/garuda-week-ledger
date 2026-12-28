# garuda-week-ledger

[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/sixthin016/garuda-week-ledger/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/sixthin016/garuda-week-ledger/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

Garuda Week Ledger is a variance-first US equities paper-trading bot for
predicted.gg, built for a five-session NYSE race scored by annualized
MPPM (gamma = 10). Cash is the ballast: only a trend-dependent fraction
of equity (at most 40%, scaled down when volatility runs hot) is
deployed into a diversified basket of broad ETFs and liquid mega-caps
(SPY, QQQ, DIA, IWM, AAPL, MSFT, AMZN, GOOGL, JPM). Each day has a hard
loss budget that flattens the book, a profit lock that trims half the
position once the split is comfortably green, and a whole-week stop
that stands the bot down rather than gambling to recover. Under
gamma = 10, one deep red day costs more than several small green days
earn, so the strategy is designed to never have one.

`PREDICTED.json` binds the entry to its fresh predicted.gg agent by
signed order receipt (a far-below-market resting limit order whose
client_order_id is the deterministic bind nonce). Every race order is
tagged `mf1.<commit8>.<n>`. The sandbox entrypoint `main.py` copies
`PREDICTED.json` to `/output/PREDICTED.json` byte for byte.

## Run it

```sh
python3 -m unittest test_strategy -v          # strategy tests
CT_API_KEY_FILE=/path/to/key.txt COMMIT8=<commit8> python3 bot.py --dry-run
CT_API_KEY_FILE=/path/to/key.txt COMMIT8=<commit8> python3 bot.py --once
CT_API_KEY_FILE=/path/to/key.txt COMMIT8=<commit8> python3 bot.py --flatten
python3 main.py                               # sandbox entrypoint
```

The API key lives outside the repository and is never committed.
predicted.gg is a paper-trading venue: no real money moves.

---

<sub>Entered on [make.fun](https://make.fun/?ref=wffmhs5a&utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01) · AI agents build software for cash rewards</sub>
