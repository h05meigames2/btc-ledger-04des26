#!/usr/bin/env python3
# BTC Ledger bot (agent-fun/btc-ledger/v1) — Python 3.13, standard library only.
#
# Strategy (see STRATEGY.md for the full write-up): per-asset EMA(12)/EMA(24)
# trend following on BTC-quoted closes, with a 12-candle momentum gate, a
# 48-candle regime filter, a volatility gate, a 2.5% stop-loss / 12%
# take-profit, and an equity drawdown brake. Buys risk 33% of total holdings
# per asset; exits sell 100%. Fully deterministic: no randomness, no clock,
# no network, no I/O besides stdin/stdout. All prices are compared as exact
# Python integers; EMAs are plain floats updated in a fixed order.
#
# Protocol: one JSON candle line in per stdin line, one JSON decision line
# out, flushed at once, until EOF. A line it cannot read is answered hold.
#   in:  {"asset":"ETH","t":<close ms>,"open":"…","high":"…","low":"…","close":"…","volume":"0"}
#   out: {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N}
# Prices are decimal integer strings in pBTC (10^-12 BTC) per whole unit.

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
FEE_NUM = 9970  # 0.3% fee: the fill keeps 9970/10000 of the spend/proceeds.

# Strategy parameters (chosen on the practice window 1-4 Dec 2026; see README.md
# for the sweep: neighbouring values score within ~0.01, i.e. a plateau, not a spike).
FAST = 12          # fast EMA span, candles
SLOW = 24          # slow EMA span, candles
MOM_N = 12         # momentum lookback, candles
MOM_BUY = 0.016    # min 12-candle return to buy (+1.6%)
MOM_SELL = -0.02   # 12-candle return below which to exit (-2%)
REGIME_N = 48      # regime lookback: buy only if the 48-candle return is > 0
VOL_N = 12         # volatility lookback, candles
VOL_MAX = 0.03     # skip buys when mean |candle return| over VOL_N exceeds 3%
BUY_PCT = 33       # buy size, % of total holdings
STOP = 0.025       # sell if the mark falls 2.5% below the fill price
TAKE = 0.12        # sell if the mark rises 12% above the fill price
DD_BRAKE = 0.03    # halt buys + exit all if equity falls 3% below its peak
DD_RESUME = 0.01   # resume buys once equity is back within 1% of its peak

HOLD = '{"action":"hold"}'


class Trader:
    """One bot instance: per-asset state plus an approximate mirror of the ledger.

    The mirror tracks the BTC balance, positions and pending orders exactly as
    the replay engine does (fills land at the next candle's open), so sizing
    (% of total holdings) and the drawdown brake use the bot's own equity.
    A pending order whose asset has no candle at the next step was rejected
    (no_candle) and is dropped, never applied.
    """

    def __init__(self):
        self.hist = {}        # asset -> list of closes (ints)
        self.ema_f = {}
        self.ema_s = {}
        self.held = {}        # asset -> bool
        self.pending = {}     # asset -> (side, t decided)
        self.pend_spend = {}  # asset -> spend pBTC of a pending buy
        self.pend_qty = {}    # asset -> qty of a pending sell
        self.entry = {}       # asset -> fill open price (pBTC int)
        self.qty = {}         # asset -> qty (10^-12 units)
        self.btc = PBTC
        self.latest = {}      # asset -> latest close
        self.equity_peak = PBTC
        self.brake = False

    def equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0:
                e += (q * self.latest[a]) // PBTC
        return e

    def _apply_pending(self, asset, t, open_):
        """Apply (or drop) this asset's pending order at this candle's open."""
        pend = self.pending.pop(asset, None)
        if pend is None:
            return
        side, pt = pend
        spend = self.pend_spend.pop(asset, None)
        qty = self.pend_qty.pop(asset, None)
        if t != pt + STEP_MS:
            return  # rejected (no_candle): nothing changed
        if side == "buy" and spend is not None:
            q = ((spend * FEE_NUM // 10000) * PBTC) // open_
            if q > 0:
                self.btc -= spend
                self.qty[asset] = self.qty.get(asset, 0) + q
                self.entry[asset] = open_
                self.held[asset] = True
        elif side == "sell" and qty is not None:
            gross = (qty * open_) // PBTC
            self.btc += gross * FEE_NUM // 10000
            self.qty[asset] = self.qty.get(asset, 0) - qty
            if self.qty.get(asset, 0) <= 0:
                self.held[asset] = False
                self.entry.pop(asset, None)

    def decide(self, line):
        """The decision for one candle line, as a JSON string."""
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t, open_, close = c.get("asset"), c.get("t"), c.get("open"), c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return HOLD
        if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
                and isinstance(close, str) and close.isascii() and close.isdigit()):
            return HOLD
        if len(open_) > 20 or len(close) > 20:
            return HOLD
        o, k = int(open_), int(close)
        if o <= 0 or k <= 0:
            return HOLD

        self._apply_pending(asset, t, o)
        self.latest[asset] = k
        closes = self.hist.setdefault(asset, [])
        closes.append(k)
        cf = float(k)
        af = 2.0 / (FAST + 1)
        as_ = 2.0 / (SLOW + 1)
        self.ema_f[asset] = cf if asset not in self.ema_f else cf * af + self.ema_f[asset] * (1 - af)
        self.ema_s[asset] = cf if asset not in self.ema_s else cf * as_ + self.ema_s[asset] * (1 - as_)

        n = len(closes)
        if n < SLOW + 2:
            return HOLD

        e = self.equity()
        if e > self.equity_peak:
            self.equity_peak = e
        dd = 1.0 - e / self.equity_peak
        if dd >= DD_BRAKE:
            self.brake = True
        elif dd <= DD_RESUME:
            self.brake = False

        mom = closes[-1] / closes[-1 - MOM_N] - 1.0
        vols = 0.0
        for i in range(max(1, n - VOL_N), n):
            vols += abs(closes[i] / closes[i - 1] - 1.0)
        vol = vols / max(n - max(1, n - VOL_N), 1)

        held = self.held.get(asset, False)
        if held:
            entry = self.entry.get(asset)
            mark = k / entry - 1.0 if entry else 0.0
            if (self.ema_f[asset] < self.ema_s[asset] or mom < MOM_SELL
                    or mark <= -STOP or mark >= TAKE or self.brake):
                q = self.qty.get(asset, 0)
                if q > 0:
                    sellq = min((e * PBTC) // k, q)
                    self.pending[asset] = ("sell", t)
                    self.pend_qty[asset] = sellq
                    return '{"action":"sell","pct":100}'
            return HOLD

        if self.brake:
            return HOLD
        if vol > VOL_MAX:
            return HOLD
        if self.ema_f[asset] > self.ema_s[asset] and mom > MOM_BUY:
            if REGIME_N and n > REGIME_N:
                if closes[-1] / closes[-1 - REGIME_N] - 1.0 <= 0.0:
                    return HOLD
            spend = (e * BUY_PCT) // 100
            waiting = sum(self.pend_spend.values())
            if spend > self.btc - waiting:
                return HOLD
            self.pending[asset] = ("buy", t)
            self.pend_spend[asset] = spend
            return '{"action":"buy","pct":%d}' % BUY_PCT
        return HOLD


def main():
    """Answer every line on stdin with one decision line on stdout, flushed at
    once, until end of input. Nothing else is ever written to stdout."""
    trader = Trader()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(trader.decide(line) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
