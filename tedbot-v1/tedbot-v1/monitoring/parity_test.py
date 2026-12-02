"""Parity test: does the live bot (15-day window, one candle at a time) see the same signals
as the backtest (full history)? Run before going live and after any engine change.

    python -m monitoring.parity_test --data data/xauusd-m1.csv --days 2
"""
from __future__ import annotations

import argparse

import pandas as pd

from backtest.run_backtest import load_m1
from engine.core import generate, prepare


def key(df: pd.DataFrame) -> set:
    return set(zip(df.signal_et.astype(str), df.trigger, df.variant, df.dir, df.sl.round(2)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--days", type=float, default=1)
    ap.add_argument("--window_days", type=float, default=15)
    a = ap.parse_args()
    m1 = load_m1(a.data).reset_index(drop=True)
    end = m1.ts.iloc[-1]
    start = end - pd.Timedelta(days=a.days)
    hist = m1[m1.ts > start - pd.Timedelta(days=60)].reset_index(drop=True)
    full = generate(prepare(hist))
    full = full[pd.to_datetime(full.signal_et) + pd.Timedelta(hours=5) > start.tz_convert(None)]
    live = []
    closes = hist.index[(hist.ts > start) & (hist.ts.dt.minute % 5 == 4)]
    for i in closes:
        w = hist.loc[:i]
        w = w[w.ts > w.ts.iloc[-1] - pd.Timedelta(days=a.window_days)]
        cd = generate(prepare(w))
        if not cd.empty:
            live.append(cd[cd.start_i == len(w)])
    live = pd.concat(live) if live else pd.DataFrame(columns=full.columns)
    kf, kl = key(full), key(live)
    both = kf & kl
    print(f"candles checked: {len(closes)}")
    print(f"backtest signals: {len(kf)}   live signals: {len(kl)}   identical: {len(both)}")
    print(f"parity: {len(both) / max(1, len(kf | kl)) * 100:.1f}%")
    only_full = pd.DataFrame(sorted(kf - kl), columns=["signal_et", "trigger", "variant", "dir", "sl"])
    only_live = pd.DataFrame(sorted(kl - kf), columns=["signal_et", "trigger", "variant", "dir", "sl"])
    if len(only_full):
        print("\nonly in backtest:\n", only_full.groupby("trigger").size().to_string())
    if len(only_live):
        print("\nonly in live:\n", only_live.groupby("trigger").size().to_string())


if __name__ == "__main__":
    main()
