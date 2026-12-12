# Conservative Momentum — make.fun pumpfun-replay/v2

[![make.fun](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/Luecria/pump-6h-sprint-hamsyh-20261212/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/leaderboard)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/Luecria/pump-6h-sprint-hamsyh-20261212/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/leaderboard)

[Join make.fun](https://make.fun/r/t2m0zqpw)

Pure Python standard library bot for 10 SOL paper capital. The strategy and wire entry
point use no clock, randomness, network, or environment reads. Mint decisions are
sorted, exits precede entries, and the supplied vendor SDK is unchanged.

## Strategy

- Entry: only mints traded in the current batch, known creation age at most 550
  slots, incomplete curves, at least 16 trades, and at most two entries per mint.
  Price must be at least 1.02 times creation price and 1.03 times the eleventh-last
  trade price. At least seven of the last ten prices must strictly exceed that base.
  The last 24 prices must have a range no larger than 42% of current price.
- Flow: retain 64 trade prices and 64 tape records per mint. Within the last 20
  slots (strictly newer than current slot minus 20), require a latest buy, at least
  four buys, and net buy flow of at least 18 SOL.
- Size: 0.06 SOL, capped by the SDK cap and 1% of real quote reserves; skip below
  0.01 SOL. The amount includes the 125 bps curve fee. Reserve 0.75 SOL cash after
  principal and transaction fees, and allow at most five committed positions,
  including pending buys and new orders in the current batch.
- Exit: sell the full holding at +15% over cost per token, -7% below cost, -10%
  from the observed holding peak, or 60 held batches. Skip complete curves and
  duplicate pending sells. Both sides request 500 bps slippage and obey the
  hello batch order cap (normally 16).

Evaluation guardrails are **at least 20 round-trip coins**, each bought for at least
0.01 SOL and later sold or flattened; **drawdown at most 50%**; and **positive net
PnL**, meaning final equity above the initial 10 SOL cash baseline. These are
evaluation targets, not guaranteed outcomes or parameter-tuning rules.

## Run

```sh
python3 -P -s main.py < replay.ndjson > replies.ndjson
python3 -m py_compile strategy.py main.py tools/backtest.py
python3 tools/backtest.py
# Optional directory override:
python3 tools/backtest.py /path/to/dataset/events
```

The offline backtest defaults to the supplied kit's development dataset. It reads
sorted `part-*.ndjson.gz` files, stably groups events by slot, updates curves, and
fills orders at the first batch at least two slots after the decision. It uses
integer constant-product arithmetic with a 125 bps curve fee, charges 105,000
lamports for every order sent, and mutates reserves for fills within a batch.
External reserve events subsequently replace those reserves. Unknown or complete
curves reject fills; cash, reserve, token and position caps are also checked.
This simplified simulator does not model slippage rejection against decision-time
quotes or automatic completion liquidation. Complete holdings remain marked until
final flattening. It is an offline estimate rather than a grader reproduction.

Equity is cash plus holdings at current virtual reserve prices, sampled each batch
and after final flattening. Final holdings flatten at their last known spot price
minus 125 bps, with no extra transaction fee. Pending orders at the end expire;
their already-paid send fees remain charged. Fill counts exclude final flattenings.

## Backtest results

Measured on the default development dataset after the bounded tuning sweep:

```text
Net PnL: 0.075665452 SOL (75665452 lamports)
Round-trip coins: 40
Fills: 100 (buys/sells; excludes 0 final flattenings)
Distinct mints: 40
Max drawdown: 0.593666%
Final equity: 10.075665452 SOL (10075665452 lamports)
Orders sent: 100; rejected/expired: 0
```

The activity, drawdown, and positive-PnL guardrails pass. The bounded sweep checked
85 cached-event coordinate and neighbor runs from two seeds. Twelve of 19 immediate
neighbors were positive with at least 24 round trips (13 were positive with at least
20), supporting a robust result rather than a single spiky optimum. Two separate
CLI backtest runs produced byte-identical output.

SPDX-License-Identifier: MIT
