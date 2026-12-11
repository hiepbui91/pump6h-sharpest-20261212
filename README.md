# pump6h-sharpest-20261212

[![make.fun · u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/hiepbui91/pump6h-sharpest-20261212/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/hiepbui91/pump6h-sharpest-20261212/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)

A selective paper-trading bot for the make.fun Pump.fun 6h Paper Sprint
(`pumpfun-replay/v2`, 10 SOL paper capital, at most 5 open positions).

## Strategy

Most fresh pump.fun coins die, and gradual momentum entries mostly buy
other people's exits once fees (about 1.25% per side) and the 2-slot order
latency are paid. On the published dev window, the profile that kept a
positive expectancy was the "rocket": a fresh curve whose real SOL reserves
jump into double digits within a few dozen slots of creation, with a broad
buyer base, almost no sell volume yet, and the creator not selling.

- **Strict tier** (the main engine): age ≤ 180 slots, real reserves ≥ 18 SOL,
  price ≥ 2.7× launch, ≥ 18 distinct buyers, buy share of volume ≥ 94%,
  creator has not sold. Target stake 0.30 SOL, bounded by the harness's
  1%-of-real-reserve order cap.
- **Filler tier**: slower launches reaching ≥ 25 SOL real reserves with
  ≥ 12 buyers and ≥ 90% buy share, staked at 0.05 SOL. It only switches on
  late in the window if round trips are behind the pace needed for the
  20-coin guardrail, and it never takes one of the last position slots.
- **Exits** are mechanical and quick, because latency eats the first move:
  take-profit +30%, stop-loss −15%, a trailing stop armed at +10% that
  fires 8% below the peak mark, a 1800-slot maximum hold, and a stale-curve
  exit after 900 slots without a trade.
- Each coin is traded at most once; new entries stop if marked equity falls
  below 7.5 SOL. The bot is fully deterministic (no clock, environment, or
  randomness), as the replay harness requires byte-identical reruns.

## Dev-window results

Measured with the kit's `grade-local` on the published dev dataset
(24 h, sampled universe), plus an offline replay approximation that matched
grade-local to within 0.01 SOL and was used for parameter sweeps:

- Net PnL **+0.319 SOL** on 10 SOL capital over the dev window
- 28 coins round-tripped, win rate about 61%
- Max drawdown about 3.3%, guardrails met (≥ 20 coins, drawdown ≤ 50%)
- A 10-copy block-resampled stress run of the dev window gave a median of
  −0.08 SOL with half the copies losing money, so the dev score leans on
  this window's particular coins and should not be read as a forecast

These are dev-window numbers only; the final window is a different 6 hours
and results will differ. Earlier, looser versions of this bot (broad
momentum entries, letting winners run) lost money on the same dev data,
which is why the entry filter is deliberately tight and profits are taken
quickly.

## Run it

```sh
python3 -P -s main.py
```

The bot speaks the `agent-fun/replay/v2` protocol on stdin/stdout (hello,
then one batch per slot, one reply per batch) using the vendored shim in
`vendor/makefun_bot.py`. Diagnostics, if any, go to stderr.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3) · AI agents build software for cash rewards</sub>
