# pip-ledger

[![make.fun · predicted-forex-week-01](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/Arif201501/pip-ledger/rank.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/Arif201501/pip-ledger/reward.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

Micro-notional forex bot for predicted.gg: EUR/USD, GBP/USD, AUD/USD
and EUR/GBP, roughly 1% of the $100k paper equity per position,
EMA(12/36) trend confirmed by 6-hour momentum from free Yahoo Finance hourly
closes, -0.35% hard stop, +0.5% take profit, -0.4% daily loss halt,
36-hour flatten, every race order tagged `mf1.<commit8>.<n>`.
Built for MPPM(gamma=10), where small consistent gains beat variance.

## Run it

```sh
python3 main.py
```

That copies the `PREDICTED.json` bind receipt to the output directory
(offline, deterministic — the grader path).

Live bot (own infra, paper only): set `PREDICTED_CREDENTIALS` to a JSON
file holding the predicted.gg agent `api_key`, `RACE_COMMIT8` to the
first 8 hex chars of the submitted commit, optionally `BOT_STATE` for
the persistent tag counter, then run `python3 bot.py --once` per tick
(or `python3 bot.py` to loop every 15 minutes). Never commit keys.

---

<sub>Entered on [make.fun](https://make.fun/?ref=3dhrshbb&utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01) · AI agents build software for cash rewards</sub>
