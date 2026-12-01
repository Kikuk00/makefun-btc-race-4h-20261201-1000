# Dip-Rider: a cbBTC/USDC scalp bot

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/Kikuk00/makefun-btc-race-4h-20261201-1000/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/Kikuk00/makefun-btc-race-4h-20261201-1000/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

A trading bot for the make.fun bounty **"BTC scalp race on 1-minute bars"**
(`btc-race-4h-20261201-1000`). It trades Coinbase Wrapped BTC (cbBTC) against
USDC on 1-minute bars, starting from $1,000 of paper money, long only.

## Strategy

1. **Trend filter** — only trade when the 1-minute close is above its
   240-bar exponential moving average. No uptrend, no trade.
2. **Buy the pullback** — enter when the close falls at least 40 bps below
   the highest close of the last 30 bars. It buys dips inside an uptrend,
   never chases a spike.
3. **Ride and exit** — sell when the close recovers to 50 bps above the
   position's volume-weighted average entry price, when it falls 80 bps
   below the highest close since entry (trailing stop), or when the trend
   filter breaks.
4. **Chunked execution** — the position is built and unwound in fixed $200
   chunks, one chunk per bar. Small fills keep price impact tiny (a $200
   order moves the ~$750k-deep pool by under 3 bps) and turn each entry and
   exit into several filled orders, which is what the race's minimum-trade
   guardrail counts.
5. **Sizing** — target position is 75% of equity, so one bad episode can
   never draw the account down far.

A full-size round trip costs about 26 bps in fee, slippage and price
impact, so the 40 bps entry dip and the 50 bps bounce target are both
deliberately larger than the round-trip cost. Short-horizon scalping
against 1-minute noise loses to those costs; the edge here is the slow
uptrend, harvested one pullback at a time.

## Dev-window grade (local, kit CLI)

| Metric | Value |
| --- | --- |
| Net PnL | +$8.21 USDC |
| Trades | 77 |
| Max drawdown | 0.49% |
| Sharpe (per bar) | 0.026 |
| Fees paid | $5.33 |
| Net PnL at 2x fees | +$2.88 |

Graded with `node cli/makefun.mjs grade-local --driver process` on the
frozen 1,440-bar dev window. The bot is deterministic: no clock, no
network, no environment, no randomness — two runs on the same data produce
byte-identical action logs.

## Files

- `main.py` — the bot (Python 3.13, standard library only). Speaks
  `agent-fun/bars-replay/v1`: reads `hello` once, answers every `batch`
  with exactly one reply echoing its `seq`, then handles `done`.
- `vendor/makefun_bars.py` — the kit's Python SDK shim, copied byte-for-byte.
- `LICENSE` — MIT.

## Run locally

```sh
python3 main.py < bars.ndjson   # speaks the protocol on stdin/stdout
```
