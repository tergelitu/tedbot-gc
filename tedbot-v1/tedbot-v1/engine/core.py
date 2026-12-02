"""tedbot-v1 signal engine.

ONE codebase for backtest and live: both call `prepare()` -> `generate()` -> `add_context()`.
Input: M1 bars in UTC (columns: ts, open, high, low, close, volume).
Sessions, killzones and trading days use fixed UTC-5 (as agreed).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

PIP = 0.10                     # 1 pip = $0.10 on XAUUSD
BUF = 3 * PIP                  # SL buffer beyond structure
ET = pd.Timedelta(hours=5)     # UTC-5
SWING_N = 3                    # 3-bar pivots on 5m
LIMIT_EXPIRY_MIN = 120         # limit orders live 2h
ZONE_TOL = 20 * PIP            # "at the zone" tolerance


def session_of(hour: int) -> str | None:
    if hour >= 18 or hour < 1:
        return "asia"
    if hour < 7:
        return "london"
    if hour < 12:
        return "new-york"
    return None


def in_killzone(hour: int) -> bool:
    return 2 <= hour < 5 or 7 <= hour < 10


@dataclass
class Market:
    m1: pd.DataFrame
    O: np.ndarray
    H: np.ndarray
    L: np.ndarray
    C: np.ndarray
    V: np.ndarray
    et: pd.Series
    b5: pd.DataFrame
    b60: pd.DataFrame
    prev_bias: dict
    n: int
    events: dict = field(default_factory=dict)


def _bars(m1: pd.DataFrame, et: pd.Series, freq: str) -> pd.DataFrame:
    key = et.dt.floor(freq)
    g = m1.groupby(key, sort=True)
    idx = pd.Series(np.arange(len(m1)), index=m1.index).groupby(key.values)
    b = pd.DataFrame({
        "et": g.open.first().index,
        "open": g.open.first().values, "high": g.high.max().values,
        "low": g.low.min().values, "close": g.close.last().values,
        "first_i": idx.min().values, "last_i": idx.max().values,
    })
    return b.reset_index(drop=True)


def prepare(m1: pd.DataFrame) -> Market:
    m1 = m1.reset_index(drop=True).copy()
    m1["ts"] = pd.to_datetime(m1["ts"], utc=True)
    et = (m1["ts"] - ET).dt.tz_localize(None)
    b5 = _bars(m1, et, "5min")
    b60 = _bars(m1, et, "60min")
    # drop a still-forming last bar (live runs every 5m; a 1h bar is complete only at minute 59)
    if len(b5) and et.iloc[int(b5.last_i.iloc[-1])].minute % 5 != 4:
        b5 = b5.iloc[:-1].reset_index(drop=True)
    if len(b60) and et.iloc[int(b60.last_i.iloc[-1])].minute != 59:
        b60 = b60.iloc[:-1].reset_index(drop=True)
    tday = (et + pd.Timedelta(hours=7)).dt.date            # trading day starts 17:00 UTC-5
    d = m1.groupby(tday.values).agg(o=("open", "first"), c=("close", "last"), h=("high", "max"), l=("low", "min"))
    prev_bias = np.sign(d.c - d.o).shift(1).to_dict()
    mk = Market(m1, m1.open.values, m1.high.values, m1.low.values, m1.close.values,
                m1.volume.values.astype(float), et, b5, b60, prev_bias, len(m1))
    mk.daily = d
    b5["tday"] = (b5.et + pd.Timedelta(hours=7)).dt.date
    b5["sess"] = [session_of(t.hour) for t in b5.et]
    return mk


# ---------------------------------------------------------------- helpers
def _bias_ok(mk: Market, et_ts, dr: int) -> bool:
    return mk.prev_bias.get((pd.Timestamp(et_ts) + pd.Timedelta(hours=7)).date(), 0) == dr


def _cand(mk, out, trigger, variant, dr, bar_row, bar_minutes, kind, sl, price=None, expiry=LIMIT_EXPIRY_MIN):
    """Signal is known when `bar_row` closes; orders are active from the next M1 bar (start_i)."""
    close_et = pd.Timestamp(bar_row.et) + pd.Timedelta(minutes=bar_minutes)
    sess = session_of(close_et.hour)
    if sess is None:
        return
    start = int(bar_row.last_i) + 1
    if start > mk.n:
        return
    out.append(dict(trigger=trigger, variant=variant, dir=int(dr), start_i=start, kind=kind,
                    price=None if price is None else float(price), exp_i=start + (expiry if kind == "limit" else 0),
                    sl=float(sl), sess=sess, bias_ok=_bias_ok(mk, bar_row.et, dr), signal_et=close_et))


def _poc(mk: Market, a: int, b: int, bin_size: float = 0.5) -> float:
    L, H, V = mk.L, mk.H, mk.V
    lo = L[a:b + 1].min(); hi = H[a:b + 1].max()
    nb = int((hi - lo) / bin_size) + 1
    prof = np.zeros(nb)
    for k in range(a, b + 1):
        i0 = int((L[k] - lo) / bin_size); i1 = int((H[k] - lo) / bin_size)
        prof[i0:i1 + 1] += V[k] / (i1 - i0 + 1)
    return lo + (np.argmax(prof) + 0.5) * bin_size


# ---------------------------------------------------------------- triggers
def _gaps(mk: Market, out: list):
    """NWOG / NDOG zones + rejection signals. Zones are kept for context flags."""
    ts = mk.m1.ts.values
    dt_min = np.diff(ts).astype("timedelta64[m]").astype(int)
    zones = {"NWOG": [], "NDOG": []}
    gaps = []
    b5_last = mk.b5.last_i.values
    for i in np.where(dt_min >= 30)[0]:
        fc, so = mk.C[i], mk.O[i + 1]
        if abs(fc - so) < 10 * PIP:
            continue
        kind = "NWOG" if dt_min[i] >= 1440 else "NDOG"
        s = i + 1
        e = min(mk.n, s + (7 * 1440 if kind == "NWOG" else 1440))
        seg = mk.H[s:e] >= fc if fc > so else mk.L[s:e] <= fc
        dead = s + int(np.argmax(seg)) if seg.any() else e
        lo, hi = min(fc, so), max(fc, so)
        zones[kind].append((s, dead, lo, hi))
        gaps.append((kind, s, lo, hi))
    # rejection signals: zone valid until the next gap (same kind for NWOG) or until one candle fills it
    for k, (kind, s, lo, hi) in enumerate(gaps):
        nxt = [g[1] for g in gaps[k + 1:] if g[0] == kind or kind == "NDOG"]
        e = nxt[0] if nxt else mk.n
        sel = np.where((b5_last >= s) & (b5_last < e))[0]
        for j in sel[1:]:
            r, p = mk.b5.iloc[j], mk.b5.iloc[j - 1]
            touch = r.low <= hi and r.high >= lo
            if touch and p.low > hi and r.close > hi:
                _cand(mk, out, kind, "rejection", 1, r, 5, "market", min(lo, r.low) - BUF)
            elif touch and p.high < lo and r.close < lo:
                _cand(mk, out, kind, "rejection", -1, r, 5, "market", max(hi, r.high) + BUF)
            if r.low <= lo and r.high >= hi:
                break
    mk.events["zones"] = {k: np.array(v) if v else np.zeros((0, 4)) for k, v in zones.items()}


def _sweeps(mk: Market, out: list):
    b5 = mk.b5
    d = mk.daily.copy()
    d.index = pd.to_datetime(d.index)
    lv = pd.DataFrame(index=d.index)
    lv["pdh"] = d.h.shift(1); lv["pdl"] = d.l.shift(1)
    wk = d.resample("W-FRI").agg({"h": "max", "l": "min"})
    lv["pwh"] = wk.h.shift(1).reindex(d.index, method="ffill"); lv["pwl"] = wk.l.shift(1).reindex(d.index, method="ffill")
    lv.index = lv.index.date
    for s in ("asia", "london"):
        x = b5[b5.sess == s].groupby("tday").agg(h=("high", "max"), l=("low", "min"), end=("et", "max"))
        lv[f"{s}_h"] = x.h; lv[f"{s}_l"] = x.l; lv[f"{s}_end"] = x.end
    levels = {"PDH": ("pdh", -1), "PDL": ("pdl", 1), "PWH": ("pwh", -1), "PWL": ("pwl", 1),
              "Asia high": ("asia_h", -1), "Asia low": ("asia_l", 1), "London high": ("london_h", -1), "London low": ("london_l", 1)}
    ev = {1: [], -1: []}
    for td, day in b5.groupby("tday"):
        if td not in lv.index:
            continue
        row = lv.loc[td]
        for name, (col, dr) in levels.items():
            level = row[col]
            if pd.isna(level):
                continue
            if name.startswith("Asia"):
                ok = day.et > row["asia_end"] if not pd.isna(row["asia_end"]) else day.et < day.et.min()
            elif name.startswith("London"):
                ok = (day.et > row["london_end"]) & (day.sess == "new-york") if not pd.isna(row["london_end"]) else day.et < day.et.min()
            else:
                ok = pd.Series(True, index=day.index)
            dd = day[ok & day.sess.notna()]
            hit = dd[(dd.high > level) & (dd.close < level)] if dr == -1 else dd[(dd.low < level) & (dd.close > level)]
            if len(hit):
                r = hit.iloc[0]
                _cand(mk, out, "Liq sweep", name, dr, r, 5, "market", (r.high + BUF) if dr == -1 else (r.low - BUF))
                ev[dr].append(int(r.last_i) + 1)
    mk.events["sweep"] = {k: np.sort(np.array(v, dtype=int)) for k, v in ev.items()}


def _fvg(mk: Market, out: list, bars: pd.DataFrame, tf: str, minutes: int, min_size: float, expiry: int):
    h, l = bars.high.values, bars.low.values
    zones = {1: [], -1: []}
    for i in range(2, len(bars)):
        r = bars.iloc[i]
        if l[i] - h[i - 2] >= min_size:
            _cand(mk, out, f"FVG {tf}", "edge", 1, r, minutes, "limit", l[i - 2] - BUF, l[i], expiry)
            if tf == "1h":
                s = int(r.last_i) + 1; e = min(mk.n, s + 2 * 1440); seg = mk.L[s:e] <= h[i - 2]
                zones[1].append((s, s + int(np.argmax(seg)) if seg.any() else e, h[i - 2], l[i]))
        elif l[i - 2] - h[i] >= min_size:
            _cand(mk, out, f"FVG {tf}", "edge", -1, r, minutes, "limit", h[i - 2] + BUF, h[i], expiry)
            if tf == "1h":
                s = int(r.last_i) + 1; e = min(mk.n, s + 2 * 1440); seg = mk.H[s:e] >= l[i - 2]
                zones[-1].append((s, s + int(np.argmax(seg)) if seg.any() else e, h[i], l[i - 2]))
    if tf == "1h":
        mk.events["htf_fvg"] = {k: np.array(v) if v else np.zeros((0, 4)) for k, v in zones.items()}


def _structure(mk: Market, out: list):
    """5m swings (3-bar pivots). A break counts only on a 5m CLOSE beyond the last swing.
    Emits: Structure retest, OB, Breaker, POC retest, POC shift + structure, ICT 2022 model."""
    b5 = mk.b5
    o, h, l, c = b5.open.values, b5.high.values, b5.low.values, b5.close.values
    rng = h - l
    avg20 = pd.Series(rng).rolling(20).mean().shift(1).values
    N = SWING_N
    sh = {i for i in range(N, len(b5) - N) if h[i] == h[i - N:i + N + 1].max()}
    sl_ = {i for i in range(N, len(b5) - N) if l[i] == l[i - N:i + N + 1].min()}
    ev = {"BOS": {1: [], -1: []}, "CHoCH": {1: [], -1: []}, "POC shift": {1: [], -1: []}}
    last_sh = last_sl = prev_sh = prev_sl = None
    trend = 0; bh = bl = True
    sweep = mk.events.get("sweep", {1: np.array([]), -1: np.array([])})
    for i in range(len(b5)):
        if i - N in sh: prev_sh, last_sh, bh = last_sh, i - N, False
        if i - N in sl_: prev_sl, last_sl, bl = last_sl, i - N, False
        for dr in (1, -1):
            if dr == 1:
                if last_sh is None or bh or c[i] <= h[last_sh] or last_sl is None or last_sl >= i:
                    continue
                bh = True; kind = "BOS" if trend == 1 else "CHoCH"; trend = 1
                oi = last_sl; broken = h[last_sh]; opp = last_sh if (last_sh < last_sl) else prev_sh
            else:
                if last_sl is None or bl or c[i] >= l[last_sl] or last_sh is None or last_sh >= i:
                    continue
                bl = True; kind = "BOS" if trend == -1 else "CHoCH"; trend = -1
                oi = last_sh; broken = l[last_sl]; opp = last_sl if (last_sl < last_sh) else prev_sl
            r = b5.iloc[i]
            start = int(r.last_i) + 1
            ev[kind][dr].append(start)
            stop = (l[oi:i + 1].min() - BUF) if dr == 1 else (h[oi:i + 1].max() + BUF)
            # structure retest of the broken level
            _cand(mk, out, "Structure", kind, dr, r, 5, "limit", stop, broken)
            # order block: last opposite candle in the leg
            seg = range(oi, i)
            ob = [k for k in seg if (c[k] < o[k] if dr == 1 else c[k] > o[k])]
            if ob:
                k = ob[-1]
                _cand(mk, out, "OB", kind, dr, r, 5, "limit", (l[k] - BUF) if dr == 1 else (h[k] + BUF), h[k] if dr == 1 else l[k])
            # breaker: last same-direction candle before the swept swing (on CHoCH)
            if kind == "CHoCH":
                prev = [k for k in range(max(0, opp if opp is not None else 0), oi) if (c[k] > o[k] if dr == 1 else c[k] < o[k])]
                if prev:
                    k = prev[-1]
                    _cand(mk, out, "Breaker", "bull" if dr == 1 else "bear", dr, r, 5, "limit",
                          (l[k] - BUF) if dr == 1 else (h[k] + BUF), h[k] if dr == 1 else l[k])
            # POC of the impulse leg + POC shift
            a, b = int(b5.first_i[oi]), int(b5.last_i[i])
            if b - a <= 600:
                p_new = _poc(mk, a, b)
                shift = False
                if opp is not None and opp < oi:
                    a0 = int(b5.first_i[opp])
                    if a - 1 > a0:
                        p_old = _poc(mk, a0, a - 1)
                        shift = p_new > p_old if dr == 1 else p_new < p_old
                _cand(mk, out, "POC retest", kind, dr, r, 5, "limit", stop, p_new)
                if shift:
                    ev["POC shift"][dr].append(start)
                    _cand(mk, out, "POC shift + structure", kind, dr, r, 5, "market", stop)
            # ICT 2022 model: CHoCH by displacement candle, entry at the FVG it left
            if kind == "CHoCH" and not np.isnan(avg20[i]) and i + 1 < len(b5):
                if rng[i] >= 1.5 * avg20[i] and abs(c[i] - o[i]) >= 0.6 * rng[i]:
                    j = i + 1; fv = None
                    for k in range(j, oi + 1, -1):
                        if dr == 1 and l[k] - h[k - 2] >= 3 * PIP: fv = l[k]; break
                        if dr == -1 and l[k - 2] - h[k] >= 3 * PIP: fv = h[k]; break
                    if fv is not None:
                        stop2 = (l[oi:j + 1].min() - BUF) if dr == 1 else (h[oi:j + 1].max() + BUF)
                        a2, b2 = int(b5.first_i[oi]) - 120, int(b5.last_i[i])
                        sw = sweep.get(dr, np.array([]))
                        jj = np.searchsorted(sw, a2, "left")
                        variant = "with sweep" if (jj < len(sw) and sw[jj] <= b2) else "no sweep"
                        _cand(mk, out, "ICT 2022 model", variant, dr, b5.iloc[j], 5, "limit", stop2, fv)
    mk.events.update({k: {d: np.sort(np.array(v, dtype=int)) for d, v in vv.items()} for k, vv in ev.items()})


def generate(mk: Market) -> pd.DataFrame:
    out: list = []
    _gaps(mk, out)
    _sweeps(mk, out)
    _fvg(mk, out, mk.b5, "5m", 5, 5 * PIP, 120)
    _fvg(mk, out, mk.b60, "1h", 60, 15 * PIP, 48 * 60)
    _structure(mk, out)
    cd = pd.DataFrame(out)
    if cd.empty:
        return cd
    return cd.sort_values("start_i", kind="stable").reset_index(drop=True)


# ---------------------------------------------------------------- context flags
def _recent(arr: np.ndarray, s: int, win: int, strict_before: bool = False) -> bool:
    if arr is None or len(arr) == 0:
        return False
    j = np.searchsorted(arr, s - (1 if strict_before else 0), "right")
    return j > 0 and s - arr[j - 1] <= win


def _at_zone(z: np.ndarray, s: int, px: float) -> bool:
    if len(z) == 0:
        return False
    return bool(((z[:, 0] <= s) & (z[:, 1] > s) & (z[:, 2] - ZONE_TOL <= px) & (z[:, 3] + ZONE_TOL >= px)).any())


def add_context(mk: Market, cd: pd.DataFrame) -> pd.DataFrame:
    """Context known at signal time (start_i) at the order price."""
    if cd.empty:
        return cd
    ev, zones, fz = mk.events, mk.events["zones"], mk.events["htf_fvg"]
    rows = []
    for r in cd.itertuples():
        s, dr = r.start_i, r.dir
        px = r.price if r.kind == "limit" and r.price is not None else mk.C[min(s, mk.n) - 1]
        rows.append({
            "ctx_liq_sweep": r.trigger != "Liq sweep" and _recent(ev["sweep"][dr], s, 120),
            "ctx_bos": not r.trigger.startswith(("Structure", "POC shift")) and _recent(ev["BOS"][dr], s, 60),
            "ctx_choch": not r.trigger.startswith(("Structure", "POC shift")) and _recent(ev["CHoCH"][dr], s, 60),
            "ctx_poc_shift": not r.trigger.startswith("POC") and _recent(ev["POC shift"][dr], s, 60),
            "ctx_nwog": r.trigger != "NWOG" and _at_zone(zones["NWOG"], s, px),
            "ctx_ndog": r.trigger != "NDOG" and _at_zone(zones["NDOG"], s, px),
            "ctx_htf_fvg": r.trigger != "FVG 1h" and _at_zone(fz[dr], s, px),
            "killzone": in_killzone(pd.Timestamp(r.signal_et).hour),
        })
    return pd.concat([cd, pd.DataFrame(rows, index=cd.index)], axis=1)


def match_setup(cd: pd.DataFrame, setup: dict) -> pd.DataFrame:
    """Rows of `cd` that fit one setup definition from config/setups.yaml."""
    m = cd.trigger.isin(setup["trigger"] if isinstance(setup["trigger"], list) else [setup["trigger"]])
    if setup.get("variants"):
        m &= cd.variant.isin(setup["variants"])
    for c in setup.get("require", []) or []:
        m &= cd[f"ctx_{c}"]
    if setup.get("killzone"):
        m &= cd.killzone
    if setup.get("daily_bias"):
        m &= cd.bias_ok
    return cd[m]
