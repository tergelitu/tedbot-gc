"""High-impact USD news filter (ForexFactory weekly calendar feed). Fails open with a warning."""
from __future__ import annotations

import logging
import time

import pandas as pd
import requests

log = logging.getLogger("tedbot.news")


class News:
    def __init__(self, url: str, block_minutes: int = 30, enabled: bool = True):
        self.url, self.block, self.enabled = url, pd.Timedelta(minutes=block_minutes), enabled
        self.events: list[pd.Timestamp] = []
        self.fetched = 0.0

    def _refresh(self):
        if time.time() - self.fetched < 6 * 3600:
            return
        try:
            data = requests.get(self.url, timeout=10).json()
            self.events = [pd.Timestamp(e["date"]).tz_convert("UTC") for e in data
                           if e.get("country") == "USD" and e.get("impact") == "High"]
            self.fetched = time.time()
        except Exception as e:  # noqa: BLE001
            log.warning("news feed unavailable (%s) - news filter off until next refresh", e)
            self.fetched = time.time() - 5 * 3600   # retry in ~1h

    def blocked(self, now: pd.Timestamp) -> str | None:
        if not self.enabled:
            return None
        self._refresh()
        for t in self.events:
            if abs(now - t) <= self.block:
                return f"high-impact USD news at {t:%H:%M} UTC"
        return None
