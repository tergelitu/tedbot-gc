"""Renders a sample daily report and trade alert from fake trades (no MT5 or Telegram needed).

    python -m tests.test_reports
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import yaml

from live.store import Store
from telegram_bot.reports import Reports

ROOT = Path(__file__).resolve().parents[1]


def main():
    cfg = yaml.safe_load(open(ROOT / "config" / "settings.yaml"))
    from live.main import load_setups
    setups = load_setups()
    with tempfile.TemporaryDirectory() as d:
        s = Store(f"{d}/t.sqlite")
        day = "2026-11-20"
        fake = [("liq_sweep_ob", 1, "tp", 4.9, 245.0, "london", "2026-11-20T08:15:00+00:00"),
                ("ict2022_poc", 1, "be", -0.1, -4.0, "new-york", "2026-11-20T13:40:00+00:00"),
                ("poc_structure", -1, "sl", -1.1, -52.0, "new-york", "2026-11-20T14:25:00+00:00"),
                ("nwog", 1, "tp", 1.9, 95.0, "asia", "2026-11-21T00:10:00+00:00")]
        for sid, dr, res, r, pnl, sess, ts in fake:
            s.insert("trades", setup_id=sid, mode="demo", dir=dr, status="closed", result=res, r=r, pnl=pnl,
                     session=sess, trading_day=day, opened_utc=ts, closed_utc=ts)
        s.insert("signals", trading_day=day, setup_id="fvg", status="skipped", reason="spread 5.2 pips")
        rep = Reports(s, setups, cfg, ROOT)
        print(rep.daily(day))
        print("\n" + "=" * 40 + "\n")
        st = next(x for x in setups if x["id"] == "liq_sweep_ob")
        print(rep.new_trade(st, "demo", -1, "limit", 3712.40, 3718.10, 3683.90, 3698.15, 0.17, "london",
                            "liquidity swept, 5m close back inside"))


if __name__ == "__main__":
    main()
