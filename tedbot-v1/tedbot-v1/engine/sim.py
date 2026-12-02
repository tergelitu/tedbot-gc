"""Trade outcome simulation (backtest) with the bot's exact rules:
SL from structure (skip if > max_sl or < min_sl pips), TP = k x risk, SL to entry once price covers 50% of TP,
same-minute SL/TP = loss (conservative), cost in pips per trade, limits per session/day, one open trade per setup."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .core import PIP

NA = 10 ** 9


def fill(mk, r):
    s = int(r.start_i)
    if s >= mk.n:
        return None
    if r.kind == "market":
        return s, mk.O[s]
    e = min(int(r.exp_i), mk.n - 1)
    lo, hi = mk.L[s:e + 1], mk.H[s:e + 1]
    hit = np.where(lo <= r.price)[0] if r.dir == 1 else np.where(hi >= r.price)[0]
    stop = np.where(lo <= r.sl)[0] if r.dir == 1 else np.where(hi >= r.sl)[0]
    if not len(hit) or (len(stop) and stop[0] < hit[0]):
        return None
    return s + hit[0], r.price


def _first(mask):
    return int(np.argmax(mask)) if mask.any() else NA


def outcome(mk, fi, entry, sl, dr, k, cost_pips, max_hold=3 * 1440):
    risk = abs(entry - sl)
    tp = entry + dr * k * risk
    be = entry + dr * 0.5 * k * risk
    e = min(mk.n, fi + max_hold)
    hh, ll = mk.H[fi:e], mk.L[fi:e]
    if dr == 1:
        i_sl, i_tp, i_be = _first(ll <= sl), _first(hh >= tp), _first(hh >= be)
    else:
        i_sl, i_tp, i_be = _first(hh >= sl), _first(ll <= tp), _first(ll <= be)
    cost_r = cost_pips * PIP / risk
    if i_sl == i_tp == i_be == NA:
        return "open", dr * (mk.C[e - 1] - entry) / risk - cost_r, e - 1
    if i_sl <= i_be and i_sl <= i_tp:
        return "sl", -1 - cost_r, fi + i_sl
    if i_tp <= i_be:
        return "tp", k - cost_r, fi + i_tp
    j = i_be + 1
    rh, rl = hh[j:], ll[j:]
    a = _first(rl <= entry) if dr == 1 else _first(rh >= entry)
    b = _first(rh >= tp) if dr == 1 else _first(rl <= tp)
    if a == b == NA:
        return "open", dr * (mk.C[e - 1] - entry) / risk - cost_r, e - 1
    if a <= b:
        return "be", -cost_r, fi + j + a
    return "tp", k - cost_r, fi + j + b


def simulate(mk, cands: pd.DataFrame, k: float, cost_pips: float = 4, max_sl_pips: float = 150,
             min_sl_pips: float = 20, max_per_session: int = 2, max_per_day: int = 5) -> pd.DataFrame:
    # fill every order first, then walk in FILL order (what a live bot with one open trade would see)
    filled = []
    for r in cands.itertuples():
        f = fill(mk, r)
        if f is not None:
            filled.append((f[0], f[1], r))
    filled.sort(key=lambda x: x[0])
    rows, busy, sc, dc = [], -1, {}, {}
    for fi, entry, r in filled:
        if fi <= busy:
            continue
        risk = abs(entry - r.sl)
        if risk > max_sl_pips * PIP or risk < min_sl_pips * PIP:
            continue
        if (r.dir == 1 and r.sl >= entry) or (r.dir == -1 and r.sl <= entry):
            continue
        et = mk.et.iloc[fi]
        tday = (et + pd.Timedelta(hours=7)).date()
        skey = (tday, r.sess)
        if sc.get(skey, 0) >= max_per_session or dc.get(tday, 0) >= max_per_day:
            continue
        res, rr, xi = outcome(mk, fi, entry, r.sl, r.dir, k, cost_pips)
        busy = xi
        sc[skey] = sc.get(skey, 0) + 1
        dc[tday] = dc.get(tday, 0) + 1
        rows.append(dict(ts=mk.m1.ts.iloc[fi], dir=r.dir, sess=r.sess, entry=entry, sl=r.sl,
                         risk_pips=round(risk / PIP), result=res, r=rr))
    return pd.DataFrame(rows)


def stats(t: pd.DataFrame) -> dict:
    if t is None or t.empty:
        return {"n": 0}
    w = t.r[t.r > 0].sum(); l = -t.r[t.r < 0].sum()
    return {"n": int(len(t)), "win_rate": round(float((t.result == "tp").mean() * 100), 1),
            "be_rate": round(float((t.result == "be").mean() * 100), 1),
            "avg_r": round(float(t.r.mean()), 3), "total_r": round(float(t.r.sum()), 1),
            "profit_factor": round(float(w / l), 2) if l else None}
