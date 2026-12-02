"""Risk rules: lot size from SL distance, daily/weekly stops, session/day limits, one open trade per setup."""
from __future__ import annotations

import math

import pandas as pd

from engine.core import ET, PIP


def trading_day(ts_utc: pd.Timestamp) -> str:
    """Trading day starts 17:00 UTC-5."""
    return str((ts_utc.tz_convert(None) - ET + pd.Timedelta(hours=7)).date())


def lot_size(info, balance: float, risk_pct: float, risk_price: float) -> float:
    """Lots so that hitting SL loses risk_pct % of balance."""
    risk_money = balance * risk_pct / 100
    loss_per_lot = (risk_price / info.trade_tick_size) * info.trade_tick_value
    if loss_per_lot <= 0:
        return 0.0
    lots = risk_money / loss_per_lot
    step = info.volume_step
    lots = math.floor(lots / step) * step
    if lots < info.volume_min:
        return 0.0
    return round(min(lots, info.volume_max), 2)


class Risk:
    def __init__(self, store, cfg: dict):
        self.s, self.cfg = store, cfg

    def blocked(self, setup_id: str, mode: str, day: str, session: str) -> str | None:
        """Reason string if a new order is not allowed, else None."""
        r, lim = self.cfg["risk"], self.cfg["limits"]
        if self.s.get("halted") == "1":
            return "bot halted (/stop)"
        day_r = self.s.rows("SELECT COALESCE(SUM(r),0) v FROM trades WHERE mode=? AND trading_day=? AND status='closed'", mode, day)[0]["v"]
        if day_r <= r["daily_stop_r"]:
            return f"daily stop hit ({day_r:+.1f}R)"
        wk_start = str((pd.Timestamp(day) - pd.Timedelta(days=pd.Timestamp(day).weekday())).date())
        wk_r = self.s.rows("SELECT COALESCE(SUM(r),0) v FROM trades WHERE mode=? AND trading_day>=? AND status='closed'", mode, wk_start)[0]["v"]
        if wk_r <= r["weekly_stop_r"]:
            return f"weekly stop hit ({wk_r:+.1f}R)"
        if lim.get("one_open_trade_per_setup", True):
            n_open = self.s.rows("SELECT COUNT(*) c FROM trades WHERE setup_id=? AND status IN ('pending','open')", setup_id)[0]["c"]
            if n_open:
                return "setup already has an open/pending trade"
        n_sess = self.s.rows("SELECT COUNT(*) c FROM trades WHERE setup_id=? AND trading_day=? AND session=? AND status!='cancelled'",
                             setup_id, day, session)[0]["c"]
        if n_sess >= lim["max_per_session"]:
            return f"max {lim['max_per_session']} trades this session"
        n_day = self.s.rows("SELECT COUNT(*) c FROM trades WHERE setup_id=? AND trading_day=? AND status!='cancelled'", setup_id, day)[0]["c"]
        if n_day >= lim["max_per_day"]:
            return f"max {lim['max_per_day']} trades today"
        return None

    def sl_ok(self, risk_price: float) -> str | None:
        p = risk_price / PIP
        if p > self.cfg["risk"]["max_sl_pips"]:
            return f"SL {p:.0f} pips > max {self.cfg['risk']['max_sl_pips']}"
        if p < self.cfg["risk"]["min_sl_pips"]:
            return f"SL {p:.0f} pips < min {self.cfg['risk']['min_sl_pips']}"
        return None
