"""MetaTrader 5 connection: closed M1 bars in UTC, ticks, account and symbol info."""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

try:
    import MetaTrader5 as mt5
except ImportError:  # allows backtests / tests on machines without MT5
    mt5 = None

from engine.core import PIP


class Feed:
    def __init__(self, symbol: str, login: int | None = None, password: str | None = None,
                 server: str | None = None, path: str | None = None, utc_offset: str | int = "auto"):
        if mt5 is None:
            raise RuntimeError("MetaTrader5 package not installed: pip install MetaTrader5 (Windows only)")
        kw = {k: v for k, v in dict(login=login, password=password, server=server, path=path).items() if v}
        if not mt5.initialize(**kw):
            raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
        if not mt5.symbol_select(symbol, True):
            raise RuntimeError(f"Symbol {symbol} not found at this broker. Check config/settings.yaml bot.symbol")
        self.symbol = symbol
        self._fixed_offset = None if str(utc_offset) == "auto" else int(utc_offset)
        self._offset_h = self._fixed_offset

    # broker server time -> UTC
    def offset_hours(self) -> int:
        if self._fixed_offset is not None:
            return self._fixed_offset
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is not None:
            diff = (tick.time - time.time()) / 3600
            # only trust a fresh tick (market open): diff is then within minutes of a whole hour
            if abs(diff - round(diff)) < 0.1 and abs(diff) <= 14:
                self._offset_h = int(round(diff))
        if self._offset_h is None:
            raise RuntimeError("Could not detect broker UTC offset (market closed?). Set bot.broker_utc_offset in settings.yaml")
        return self._offset_h

    def m1(self, days: int) -> pd.DataFrame:
        """Closed M1 bars only (position 1 = last closed)."""
        n = int(days * 1440)
        r = mt5.copy_rates_from_pos(self.symbol, mt5.TIMEFRAME_M1, 1, n)
        if r is None or len(r) == 0:
            raise RuntimeError(f"No M1 data: {mt5.last_error()}")
        df = pd.DataFrame(r)
        off = self.offset_hours()
        df["ts"] = pd.to_datetime(df["time"] - off * 3600, unit="s", utc=True)
        df["volume"] = df["tick_volume"].astype(float)
        return df[["ts", "open", "high", "low", "close", "volume"]]

    def tick(self):
        return mt5.symbol_info_tick(self.symbol)

    def spread_pips(self) -> float:
        t = self.tick()
        return (t.ask - t.bid) / PIP if t else np.inf

    def account(self):
        return mt5.account_info()

    def is_demo(self) -> bool:
        a = self.account()
        return a is not None and a.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO

    def info(self):
        return mt5.symbol_info(self.symbol)
