"""Backtest every setup in config/setups.yaml with the same engine the live bot uses.

Usage:
    python -m backtest.run_backtest --data data/xauusd-m1-bid-2023-01-01-2026-11-21.csv

Data: Dukascopy CSV (timestamp in ms, open, high, low, close, volume) or an MT5 export.
Output: data/backtest_stats.json  (read by the Telegram report "Backtest" line)
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from engine.core import add_context, generate, match_setup, prepare
from engine.sim import simulate, stats

ROOT = Path(__file__).resolve().parents[1]


def load_m1(path: str) -> pd.DataFrame:
    p = Path(path)
    if p.suffix == ".parquet":
        df = pd.read_parquet(p)
    else:
        df = pd.read_csv(p, sep=None, engine="python")
        df.columns = [c.strip("<>").lower() for c in df.columns]
        if "timestamp" in df.columns:                                   # Dukascopy
            df["ts"] = pd.to_datetime(df.timestamp, unit="ms", utc=True)
        elif {"date", "time"} <= set(df.columns):                         # MT5 export (server time!)
            df["ts"] = pd.to_datetime(df.date + " " + df.time).dt.tz_localize("UTC")
        if "volume" not in df.columns:
            df["volume"] = df.get("tickvol", 1.0)
    return df[["ts", "open", "high", "low", "close", "volume"]]


def gate(t: pd.DataFrame) -> dict:
    """Strict test: positive every year, 100+ trades, still positive at 6-pip cost."""
    if t.empty:
        return {"passed": False}
    yr = t.ts.dt.year
    years = {int(y): round(float(g.r.mean()), 3) for y, g in t.groupby(yr)}
    r6 = float((t.r - 2 / t.risk_pips).mean())
    checks = {"every_year_positive": all(v > 0 for v in years.values()) and len(years) >= 4,
              "n_100": len(t) >= 100, "positive_at_6pip_cost": r6 > 0}
    return {"years": years, "avg_r_cost6": round(r6, 3), **checks, "passed": all(checks.values())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", default=str(ROOT / "data" / "backtest_stats.json"))
    a = ap.parse_args()
    t0 = time.time()
    m1 = load_m1(a.data)
    print(f"loaded {len(m1):,} M1 bars  {m1.ts.min()} -> {m1.ts.max()}")
    mk = prepare(m1)
    cd = add_context(mk, generate(mk))
    print(f"{len(cd):,} raw signals  ({time.time() - t0:.0f}s)")
    setups = yaml.safe_load(open(ROOT / "config" / "setups.yaml"))["setups"]
    cfg = yaml.safe_load(open(ROOT / "config" / "settings.yaml"))
    out = {"generated": pd.Timestamp.now("UTC").isoformat(), "data": str(a.data), "setups": {}}
    for s in setups:
        sub = match_setup(cd, s)
        t = simulate(mk, sub, s["tp_r"], cost_pips=cfg["backtest"]["cost_pips"],
                     max_sl_pips=cfg["risk"]["max_sl_pips"], min_sl_pips=cfg["risk"]["min_sl_pips"],
                     max_per_session=cfg["limits"]["max_per_session"], max_per_day=cfg["limits"]["max_per_day"])
        res = {"all": stats(t)}
        if not t.empty:
            res["build_2023_2025"] = stats(t[t.ts.dt.year <= 2025])
            res["validate_2026"] = stats(t[t.ts.dt.year == 2026])
        res["gate"] = gate(t)
        out["setups"][s["id"]] = res
        a_ = res["all"]
        print(f"{s['id']:<22} n={a_.get('n',0):>5}  wr={a_.get('win_rate','-')!s:>5}  avgR={a_.get('avg_r','-')!s:>7}  "
              f"gate={'PASS' if res['gate'].get('passed') else '-'}")
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    json.dump(out, open(a.out, "w"), indent=2, default=str)
    print(f"saved {a.out}  ({time.time() - t0:.0f}s)")


if __name__ == "__main__":
    main()
