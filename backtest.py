#!/usr/bin/env python3
"""Backtest simulator for BTC Ledger (make.fun btc-ledger/v1).

Replicates sim/btc-ledger/ledger.ts exactly, with Python ints:
- BTC-quoted candles: o = floor(o_a * 10^12 / o_btc), c = floor(c_a * 10^12 / c_btc)
- Start 1 BTC = 10^12 pBTC; fee 0.3% (9970/10000); fills at next candle open;
  equity E = BTC balance + positions at latest closes; score = floor(F * e_w / peak_w).
- Equity curve: e_0, then E after each step's fills (marked at latest closes), then F.

Usage:
  python3 backtest.py --kit <kitdir> [--bot <main.py path>] [--strategy <name>]
                     [--start-step N] [--end-step N] [--params k=v ...]
  --bot runs the bot as a subprocess over the wire protocol (exact end-to-end check).
  Without --bot it runs the Trader class from main.py in-process, so the tested
  logic is exactly the shipped logic.
"""
import argparse
import gzip
import importlib.util
import json
import os
import subprocess
import sys
import time

PBTC = 10 ** 12
START = PBTC
FEE_NUM = 9970
FEE_DEN = 10000
STEP_MS = 15 * 60_000
UNIVERSE = ["ETH", "SOL", "RAY"]


def load_steps(kit_dir):
    """Return list of steps; each step is a list of dicts {asset,t,o,h,l,c} in pBTC ints."""
    def read(name):
        out = []
        with gzip.open(os.path.join(kit_dir, "dataset", "candles", name + ".ndjson.gz"), "rt") as f:
            for line in f:
                out.append(json.loads(line))
        return out

    btc = read("BTC")
    assets = {a: read(a) for a in UNIVERSE}
    n = len(btc)
    steps = []
    for i in range(n):
        step = []
        for a in UNIVERSE:
            ca, cb = assets[a][i], btc[i]
            assert ca["t"] == cb["t"], (a, ca["t"], cb["t"])
            o = (int(ca["o"]) * PBTC) // int(cb["o"])
            c = (int(ca["c"]) * PBTC) // int(cb["c"])
            h = max(o, c, (int(ca["h"]) * PBTC) // int(cb["l"]))
            l = min(o, c, (int(ca["l"]) * PBTC) // int(cb["h"]))
            step.append({"asset": a, "t": int(ca["t"]), "o": o, "h": h, "l": l, "c": c})
        steps.append(step)
    return steps


def value(qty, price):
    return (qty * price) // PBTC


def after_fee(x):
    return (x * FEE_NUM) // FEE_DEN


def parse_decision(line):
    try:
        x = json.loads(line)
    except Exception:
        return None
    if not isinstance(x, dict):
        return None
    if x.get("action") == "hold":
        return ("hold",) if set(x) == {"action"} else None
    if x.get("action") not in ("buy", "sell"):
        return None
    if set(x) != {"action", "pct"}:
        return None
    pct = x["pct"]
    if not isinstance(pct, (int, float)) or isinstance(pct, bool):
        return None
    if pct != int(pct) or not (20 <= pct <= 100):
        return None
    return (x["action"], int(pct))


class Engine:
    def __init__(self, steps):
        self.steps = steps
        self.btc = START
        self.qty = {a: 0 for a in UNIVERSE}
        self.latest = {}
        self.curve = [START]
        self.trades = 0
        self.pending = []  # (asset, side, amount, step)
        self.rejected = 0
        self.fills = []

    def equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0:
                e += value(q, self.latest[a])
        return e

    def run(self, decide):
        last = len(self.steps) - 1
        for k, step in enumerate(self.steps):
            self._fill(k, step)
            for cd in step:
                self.latest[cd["asset"]] = cd["c"]
                self._decide_one(k, cd, decide(k, cd), k == last)
            self.curve.append(self.equity())
        self.pending = []
        for a in UNIVERSE:
            q = self.qty[a]
            if q == 0:
                continue
            gross = value(q, self.latest[a])
            b = after_fee(gross)
            self.btc += b
            self.qty[a] = 0
        self.curve.append(self.btc)

    def _decide_one(self, k, cd, line, is_last):
        d = parse_decision(line)
        if d is None or d[0] == "hold":
            if d is None:
                self.rejected += 1
            return
        if is_last:
            self.rejected += 1
            return
        action, pct = d
        want = (self.equity() * pct) // 100
        if action == "buy":
            waiting = sum(p[2] for p in self.pending if p[1] == "buy")
            if want > self.btc - waiting:
                self.rejected += 1
                return
            self.pending.append((cd["asset"], "buy", want, k))
            return
        selling = sum(p[2] for p in self.pending if p[1] == "sell" and p[0] == cd["asset"])
        left = self.qty[cd["asset"]] - selling
        if left <= 0:
            self.rejected += 1
            return
        q = (want * PBTC) // cd["c"]
        if q == 0:
            self.rejected += 1
            return
        self.pending.append((cd["asset"], "sell", min(q, left), k))

    def _fill(self, k, step):
        opens = {cd["asset"]: cd["o"] for cd in step}
        for p in self.pending:
            asset, side, amount, decided = p
            open_ = opens.get(asset)
            if open_ is None:
                self.rejected += 1
                continue
            if side == "buy":
                q = (after_fee(amount) * PBTC) // open_
                if q == 0:
                    self.rejected += 1
                    continue
                self.btc -= amount
                self.qty[asset] += q
                self.fills.append((k, asset, "buy", open_, q, amount))
            else:
                gross = value(amount, open_)
                b = after_fee(gross)
                self.btc += b
                self.qty[asset] -= amount
                self.fills.append((k, asset, "sell", open_, amount, b))
            self.trades += 1
        self.pending = []


def score_of(curve, trades):
    peak = curve[0]
    num, den = 1, 1
    for e in curve:
        if e > peak:
            peak = e
        if e * den < num * peak:
            num, den = e, peak
    final = curve[-1]
    return {
        "final_pbtc": final,
        "final_btc": final / PBTC,
        "keep_num": num,
        "keep_den": den,
        "score_pbtc": (final * num) // den,
        "score_btc": ((final * num) // den) / PBTC,
        "drawdown_ppm": ((den - num) * 1_000_000) // den,
        "trades": trades,
    }


def wire_lines(steps):
    lines = []
    for step in steps:
        for cd in step:
            lines.append(json.dumps({"asset": cd["asset"], "t": cd["t"],
                                     "open": str(cd["o"]), "high": str(cd["h"]),
                                     "low": str(cd["l"]), "close": str(cd["c"]),
                                     "volume": "0"}, separators=(",", ":")))
    return lines


def run_bot_subprocess(bot_path, steps, timeout=300):
    """Run main.py over the wire; return (decisions, elapsed_s, stderr_bytes)."""
    lines = wire_lines(steps)
    t0 = time.time()
    p = subprocess.Popen([sys.executable, "-P", "-s", bot_path],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE)
    out, err = p.communicate(("\n".join(lines) + "\n").encode(), timeout=timeout)
    elapsed = time.time() - t0
    decisions = out.decode().splitlines()
    assert p.returncode == 0, f"bot exited {p.returncode}, stderr={err[:500]!r}"
    assert len(decisions) == len(lines), f"{len(decisions)} decisions for {len(lines)} lines"
    return decisions, elapsed, err


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kit", required=True)
    ap.add_argument("--bot", default=None, help="main.py to run over the wire")
    ap.add_argument("--main", default=None, help="main.py to load Trader from (default: main.py next to backtest.py)")
    ap.add_argument("--start-step", type=int, default=0)
    ap.add_argument("--end-step", type=int, default=288)
    args = ap.parse_args()

    steps = load_steps(args.kit)[args.start_step:args.end_step]

    if args.bot:
        decisions, elapsed, err = run_bot_subprocess(args.bot, steps)
        print(f"wire run: {len(decisions)} lines in {elapsed:.2f}s, stderr {len(err)} bytes")
        it = iter(decisions)
        decide = lambda k, cd: next(it)
    else:
        main_path = args.main or os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")
        mod = load_module(main_path, "bot_main")
        trader = mod.Trader()
        decide = lambda k, cd: trader.decide(json.dumps(
            {"asset": cd["asset"], "t": cd["t"], "open": str(cd["o"]),
             "high": str(cd["h"]), "low": str(cd["l"]), "close": str(cd["c"]),
             "volume": "0"}, separators=(",", ":")))

    eng = Engine(steps)
    eng.run(decide)
    s = score_of(eng.curve, eng.trades)
    print(f"steps={len(steps)} final={s['final_btc']:.6f} BTC score={s['score_btc']:.6f} "
          f"dd={s['drawdown_ppm']/10000:.2f}% trades={s['trades']} rejected={eng.rejected}")
    return s


if __name__ == "__main__":
    main()
