# Quiet Theta Momentum — predicted-options-all-week-01

[![make.fun · predicted-options-all-week-01](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/yefan911/predicted-options-week-20261227/rank.svg)](https://make.fun/bounty/predicted-options-all-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![reward](https://make.fun/badge/predicted-options-all-week-01/yefan911/predicted-options-week-20261227/reward.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)

Live paper-trading options bot for the make.fun
`predicted-options-all-week-01` race on predicted.gg. Paper only, $0.

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output/`.
- `PREDICTED.json` — bind-by-receipt file linking this repo to the fresh
  predicted.gg agent `quiet-theta-momentum` (resting BTC-USD limit at $1,
  never fills).
- `strategy.py` — the live bot, run every 2 hours on the entrant's machine.
  Options only: small long Deribit BTC/ETH strangle legs (~1.2% of equity
  premium per tranche, gross premium cap ~15%), plus one US listed SPY call
  bought during a NYSE regular session so scoring uses the NYSE grid.
  Every order is tagged `mf1.<commit8>.<n>`; the sequence counter is
  persisted before each POST and burned on any uncertain outcome (no
  auto-retries). Reads `CT_API_KEY` and `RACE_COMMIT8` from the environment;
  no secrets in this repo.

MIT licensed.
