# Padang Crypto Drift

[![make.fun · predicted-crypto-week-02](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/zefrinr/predicted-crypto-drift-entry/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/zefrinr/predicted-crypto-drift-entry/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)

Steady, low-variance crypto strategy for the predicted.gg paper arena
(make.fun `predicted-crypto-week-02`), built for MPPM(gamma=10).

- Trades only BTC/ETH/SOL perpetuals (`BTC-PERP.HYPERLIQUID`,
  `ETH-PERP.HYPERLIQUID`, `SOL-PERP.HYPERLIQUID`) as
  `asset_class: "crypto"`, long or short, so a downtrend is traded
  instead of endured.
- Direction from a three-horizon momentum vote (12h/48h/120h spot
  candles): two horizons must agree past a scaled threshold, unanimous
  votes size up to ~9% of equity per symbol, split votes stay in cash.
- Gross exposure capped near 27% of equity, orders sliced to about
  0.5% of equity each on a 30-minute cycle. Cash is the default.
- Small BTC+ETH baseline long when every vote is flat.
- Drawdown guard flattens and pauses for 24h past a 2.5% peak drawdown.
- Every race order is tagged `mf1.<commit8>.<n>`; resting orders are
  never cancelled, so the bind order stays untouched.

Entrypoint: `main.py`. With no `PREDICTED_API_KEY` it copies
`PREDICTED.json` to `/output/PREDICTED.json` (grader mode). With the key
set it runs the live paper-trading loop. Paper only; no real money moves.

MIT licensed.
