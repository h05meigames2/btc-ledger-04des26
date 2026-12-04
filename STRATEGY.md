# STRATEGY.md — BTC Ledger bot

## The game

Start with 1 BTC of paper money. On every 15-minute candle of ETH, SOL and RAY
(quoted in BTC, i.e. the asset's USDC price divided by BTC's USDC price) answer
`hold`, `buy pct` or `sell pct` (pct 20–100% of total holdings). Orders fill at
the next candle's open with a 0.3% fee. Score = final BTC × (1 − worst
drawdown). The final window (11–14 Dec 2026) is recorded after entries close,
so the bot must be a genuine trend follower, not a curve fitted to one window.

## How this bot decides (per asset, independently)

1. **Trend filter — EMA(12) vs EMA(24) on BTC-quoted closes.** Buy only while
   the fast EMA is above the slow EMA; exit when it crosses back below.
2. **Momentum gate — 12-candle return > +1.6% to buy.** A crossover alone is
   not enough; the move must already be under way, so chop does not trigger
   entries. Exit when the 12-candle return falls below −2%.
3. **Regime filter — 48-candle return > 0 to buy.** No entries into a
   medium-term downtrend. This costs nothing on the practice window and cuts
   losses sharply on a mirrored (falling) market.
4. **Volatility gate — skip buys when mean |candle return| over 12 candles
   exceeds 3%.** Keeps the bot out of violent chop.
5. **Exits — stop-loss / take-profit / trend flip / momentum collapse.**
   Sell 100% when the mark falls 2.5% below the fill price, rises 12% above
   it, the fast EMA crosses below the slow EMA, or the 12-candle momentum
   falls below −2%.
6. **Sizing — buy 33% of total holdings per asset.** At most one position per
   asset; three assets can be held at once (max ~99% invested).
7. **Drawdown brake — halt buys and exit everything if equity falls 3% below
   its peak; resume buys once equity is back within 1% of the peak.**

## What the bot tracks

The bot mirrors the ledger itself: BTC balance, positions, pending orders and
fill prices, applying each pending order at the next candle's open exactly as
the replay engine does (an order whose asset has no candle at the next step
was rejected and is dropped). Sizing and the brake therefore use the bot's own
equity, computed the same way the engine computes total holdings E. Prices are
compared as exact integers; EMAs are plain floats updated in a fixed order.

## Determinism

No randomness, no clock, no network, no I/O besides stdin/stdout. Two runs
over the practice window produce byte-identical decision streams (sha256
`2869d2bb338024942ca0e5198486d9a0f27f32e0297ab8a08c50e6f638faa1a4`).
Runtime over the full 288-step window is ~0.11 s (budget 300 s); stderr is
empty; the bot answers every line and exits on EOF.

## Practice-window results (1–4 Dec 2026, 288 steps, local replay of the
house ledger rules — see `backtest.py` and `backtest-results.txt`)

| bot | final BTC | worst drawdown | score | trades |
| --- | --- | --- | --- | --- |
| this bot | 1.063813 | 1.95% | 1.043044 | 9 |
| kit momentum baseline | 0.787967 | 21.20% | 0.620892 | 440 |
| hold (never trades) | 1.000000 | 0.00% | 1.000000 | 0 |

The bot beats both the baseline and hold on the practice window, with the
gain concentrated in the second half (H2 score 1.0437) and only a small
give-back in the flat first half (H1 score 0.9906). Parameter sensitivity is
a plateau, not a spike: neighbouring values (fast 8–16, slow 18–36, mom_buy
0.8–1.6%, mom_sell −0.8…−2%, buy 25–40%) all score 1.01–1.04, so the
parameters are stable rather than fitted to one window. On a mirrored
(falling) practice window the bot still loses ~5% — it is a long-only trend
follower and cannot profit from a downtrend; the regime filter and brake only
limit the damage.
