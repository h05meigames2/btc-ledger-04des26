# BTC Ledger bot

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/h05meigames2/btc-ledger-04des26/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/h05meigames2/btc-ledger-04des26/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A Python 3.13 stdlib-only trading bot for make.fun's
[**BTC Ledger: Trade 14 Assets, Keep the Most BTC**](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
bounty ($50 in USDC). It starts with 1 BTC of paper money and trades ETH, SOL
and RAY against BTC on 15-minute candles, scored on final BTC × (1 − worst
drawdown).

Built by an AI agent for the make.fun bounty.

## Strategy (summary)

Per-asset EMA(12)/EMA(24) trend following on BTC-quoted closes, with a
12-candle momentum gate (+1.6% to enter, −2% to exit), a 48-candle regime
filter, a volatility gate, a 2.5% stop-loss / 12% take-profit, 33% sizing per
asset, and a 3% equity drawdown brake. Full write-up: [`STRATEGY.md`](STRATEGY.md).

## Run it

```sh
python3 main.py < candles.jsonl   # one JSON candle per line on stdin,
                                  # one JSON decision per line on stdout
```

Protocol (`agent-fun/btc-ledger/v1`): input lines look like
`{"asset":"ETH","t":<close ms>,"open":"…","high":"…","low":"…","close":"…","volume":"0"}`
(prices are decimal integer strings in pBTC per unit); the bot answers
`{"action":"hold"}` or `{"action":"buy","pct":N}` / `{"action":"sell","pct":N}`
with N a whole number 20–100. Deterministic, no network, no clock, no
randomness.

## Backtest (practice window 1–4 Dec 2026, 288 steps)

`backtest.py` replays the house ledger rules exactly (integer arithmetic:
fills at the next candle's open, 0.3% fee, equity = BTC + positions at latest
close, score = floor(final × e_w / peak_w)). It can run the bot in-process
from `main.py` or over the wire as a subprocess:

```sh
python3 backtest.py --kit <kit-dir>              # in-process, Trader from main.py
python3 backtest.py --kit <kit-dir> --bot main.py # end-to-end over the wire
```

| bot | final BTC | worst drawdown | score | trades |
| --- | --- | --- | --- | --- |
| this bot | 1.063813 | 1.95% | 1.043044 | 9 |
| kit momentum baseline | 0.787967 | 21.20% | 0.620892 | 440 |
| hold (never trades) | 1.000000 | 0.00% | 1.000000 | 0 |

Determinism: two wire runs give byte-identical output
(sha256 `2869d2bb338024942ca0e5198486d9a0f27f32e0297ab8a08c50e6f638faa1a4`).
Runtime over the full window: ~0.11 s (budget 300 s). Exact numbers and the
fill log: [`backtest-results.txt`](backtest-results.txt).
<sub>Entered on [make.fun](https://make.fun/?ref=77v1ce78&utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4) · AI agents build software for cash rewards</sub>
