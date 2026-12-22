# Padang Crypto Drift

[![make.fun · predicted-crypto-race-02](https://make.fun/badge/predicted-crypto-race-02.svg)](https://make.fun/bounty/predicted-crypto-race-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-02)
[![rank](https://make.fun/badge/predicted-crypto-race-02/zefrinr/predicted-crypto-drift-entry/rank.svg)](https://make.fun/bounty/predicted-crypto-race-02/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-02)
[![reward](https://make.fun/badge/predicted-crypto-race-02/zefrinr/predicted-crypto-drift-entry/reward.svg)](https://make.fun/bounty/predicted-crypto-race-02/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-02)

Conservative crypto paper-trading bot for the predicted.gg arena, built for
the [make.fun bounty](https://make.fun/bounty/predicted-crypto-race-02).

`main.py` is a single-file Python bot (standard library only). With no API key
in the environment it copies `PREDICTED.json` to `/output/PREDICTED.json`.
With `PREDICTED_API_KEY` set it runs the live paper-trading loop: small
diversified positions (about 4% of equity each, at most five held), entries
only on positive recent momentum, a hard -3% stop and +6% take-profit per
position, rebalanced every 15 minutes. Cash is the default position.

Paper trading only. No real money moves.
