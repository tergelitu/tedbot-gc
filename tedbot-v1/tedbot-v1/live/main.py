"""tedbot-v1 main loop.

    python -m live.main            # runs 24/5
    python -m live.main --dry-run  # signals + Telegram only, never sends orders

Each closed 5m candle: read 15 days of M1 -> same engine as the backtest -> signals from THIS candle ->
checks (mode vs account, news, spread, limits, SL size) -> order with SL/TP on the server.
"""
from __future__ import annotations

import argparse
import logging
import os
import time
from pathlib import Path

import pandas as pd
import yaml
from dotenv import load_dotenv

from engine.core import ET, PIP, add_context, generate, match_setup, prepare
from live.executor import Executor
from live.mt5_feed import Feed
from live.news import News
from live.risk import Risk, lot_size, trading_day
from live.store import Store
from telegram_bot.notifier import Silent, Telegram
from telegram_bot.reports import POSTER, Notify, Reports, daily_poster

ROOT = Path(__file__).resolve().parents[1]
log = logging.getLogger("tedbot")

WHY = {"Liq sweep": "liquidity swept, 5m close back inside", "OB": "5m break -> order block retest",
       "ICT 2022 model": "displacement CHoCH -> FVG entry", "POC shift + structure": "5m break with POC shift",
       "POC retest": "5m break -> leg POC retest", "FVG 5m": "5m FVG retest", "FVG 1h": "1h FVG retest",
       "Breaker": "CHoCH -> breaker retest", "NWOG": "NWOG rejection", "NDOG": "NDOG rejection",
       "Structure": "5m break -> level retest"}


def load_setups():
    setups = yaml.safe_load(open(ROOT / "config" / "setups.yaml"))["setups"]
    for s in setups:                      # YAML reads a bare off as False
        s["mode"] = "off" if s["mode"] is False else str(s["mode"])
    return setups


class Bot:
    def __init__(self, dry_run: bool):
        load_dotenv(ROOT / "config" / ".env")
        self.cfg = yaml.safe_load(open(ROOT / "config" / "settings.yaml"))
        self.setups = load_setups()
        self.dry = dry_run
        self.store = Store(str(ROOT / "data" / "tedbot.sqlite"))
        tok, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
        self.tg = Telegram(tok, chat) if tok and chat else Silent()
        self.feed = Feed(self.cfg["bot"]["symbol"], login=int(os.getenv("MT5_LOGIN") or 0) or None,
                         password=os.getenv("MT5_PASSWORD"), server=os.getenv("MT5_SERVER"),
                         path=os.getenv("MT5_PATH"), utc_offset=self.cfg["bot"].get("broker_utc_offset", "auto"))
        self.risk = Risk(self.store, self.cfg)
        names = {s["id"]: s["name"] for s in self.setups}
        self.reports = Reports(self.store, self.setups, self.cfg, ROOT)
        self.exe = Executor(self.feed, self.store, Notify(self.tg, names), [s["id"] for s in self.setups])
        n = self.cfg["news"]
        self.news = News(n["feed"], n["block_minutes"], n["enabled"])
        self.account_mode = "demo" if self.feed.is_demo() else "live"

    # ------------------------------------------------------------------ modes
    def mode_of(self, s) -> str:
        return self.store.get(f"mode:{s['id']}", s["mode"])

    def can_trade(self, mode: str) -> str | None:
        if self.dry:
            return "dry run"
        if mode == "demo" and self.account_mode != "demo":
            return "setup is in demo mode but MT5 is logged into a REAL account"
        if mode == "live":
            if self.account_mode != "live":
                return "setup is live but MT5 is logged into a demo account"
            if not self.cfg["risk"]["allow_live"]:
                return "live trading not enabled (risk.allow_live: false)"
        return None

    # ------------------------------------------------------------------ signals
    def on_candle_close(self, m1: pd.DataFrame):
        mk = prepare(m1)
        cd = generate(mk)
        if cd.empty:
            return
        cd = add_context(mk, cd)
        new = cd[cd.start_i == mk.n]                     # signals created by the candle that just closed
        if new.empty:
            return
        now = pd.Timestamp.now("UTC")
        day = trading_day(m1.ts.iloc[-1])
        last_close = mk.C[-1]
        for s in self.setups:
            mode = self.mode_of(s)
            if mode == "off":
                continue
            for r in match_setup(new, s).itertuples():
                entry = r.price if r.kind == "limit" else last_close
                risk_p = abs(entry - r.sl)
                tp = entry + r.dir * s["tp_r"] * risk_p
                be = entry + r.dir * 0.5 * s["tp_r"] * risk_p
                sig = dict(ts_utc=str(now), trading_day=day, session=r.sess, setup_id=s["id"], mode=mode, dir=int(r.dir),
                           kind=r.kind, entry=entry, sl=r.sl, tp=tp, be=be, risk_pips=risk_p / PIP)
                reason = (self.risk.sl_ok(risk_p) or self.risk.blocked(s["id"], mode, day, r.sess)
                          or self.news.blocked(now)
                          or (f"spread {self.feed.spread_pips():.1f} pips" if self.feed.spread_pips() > self.cfg["risk"]["max_spread_pips"] else None))
                if mode == "alert" and not reason:
                    self.store.insert("signals", **sig, status="alert", reason="")
                    self.tg.photo(POSTER["you_decide"], self.reports.new_trade(s, "alert · you decide", r.dir, r.kind, entry, r.sl, tp, be, "-", r.sess, WHY.get(r.trigger, r.trigger)))
                    continue
                reason = reason or self.can_trade(mode)
                lots = 0.0
                if not reason:
                    acc = self.feed.account()
                    lots = lot_size(self.feed.info(), acc.balance, self.cfg["risk"]["risk_per_trade_pct"], risk_p)
                    if lots <= 0:
                        reason = "lot size below broker minimum at this risk %"
                if reason:
                    self.store.insert("signals", **sig, status="skipped", reason=reason)
                    log.info("skip %s: %s", s["id"], reason)
                    continue
                sid = self.store.insert("signals", **sig, status="placed", reason="")
                expiry_min = 48 * 60 if r.trigger == "FVG 1h" else 120
                tid = self.store.insert("trades", signal_id=sid, setup_id=s["id"], mode=mode, dir=int(r.dir), lots=lots,
                                        entry=entry, sl=r.sl, tp=tp, be=be, risk_price=risk_p, status="new",
                                        trading_day=day, session=r.sess,
                                        expires_utc=str(now + pd.Timedelta(minutes=expiry_min)))
                ok, ticket, msg = self.exe.place(tid, s["id"], r.dir, entry, r.sl, tp, lots, f"tedbot {s['id']}")
                if not ok:
                    self.store.update("trades", tid, status="cancelled", result="rejected")
                    self.tg.send(self.reports.skipped(s, msg))
                    continue
                if self.cfg["telegram"]["send_trade_alerts"]:
                    self.tg.photo(POSTER["new_trade"], self.reports.new_trade(s, mode, r.dir, "market" if msg == "open" else "limit",
                                                                         entry, r.sl, tp, be, lots, r.sess, WHY.get(r.trigger, r.trigger)))

    # ------------------------------------------------------------------ commands
    def handle(self, cmd: str):
        parts = cmd.split()
        c = parts[0].lower()
        if c == "/status":
            a = self.feed.account()
            op = self.store.rows("SELECT COUNT(*) c FROM trades WHERE status IN ('pending','open')")[0]["c"]
            self.tg.send(f"<b>tedbot-v1</b> · {'HALTED' if self.store.get('halted') == '1' else 'running'}\n"
                         f"Account: {self.account_mode} · balance {a.balance:,.2f} · equity {a.equity:,.2f}\n"
                         f"Open/pending: {op} · spread {self.feed.spread_pips():.1f} pips")
        elif c == "/stop":
            self.store.set("halted", "1"); self.tg.send("tedbot-v1 halted. Open trades keep their SL/TP. /start to resume.")
        elif c == "/start":
            self.store.set("halted", "0"); self.tg.send("tedbot-v1 resumed.")
        elif c == "/setups":
            self.tg.send(self.reports.setups_list())
        elif c == "/report":
            self.send_daily(trading_day(pd.Timestamp.now("UTC") - pd.Timedelta(hours=1)))
        elif c == "/mode" and len(parts) == 3 and parts[2] in ("live", "demo", "alert", "off"):
            if any(s["id"] == parts[1] for s in self.setups):
                self.store.set(f"mode:{parts[1]}", parts[2]); self.tg.send(f"{parts[1]} set to {parts[2]}")
            else:
                self.tg.send("unknown setup id · /setups for the list")
        else:
            self.tg.send("/status  /report  /setups  /stop  /start  /mode &lt;setup_id&gt; &lt;live|demo|alert|off&gt;")

    def send_daily(self, day: str):
        """Daily report with the poster that matches the day: win -> 01, quiet -> 03, loss -> 04."""
        t = self.store.df("SELECT r FROM trades WHERE trading_day=? AND status='closed'", day)
        poster = daily_poster(float(t.r.sum()) if len(t) else None, len(t))
        self.tg.photo(poster, "")          # poster first, then the full report as text
        self.tg.send(self.reports.daily(day))

    # ------------------------------------------------------------------ loop
    def run(self):
        self.tg.photo(POSTER["online"], f"<b>tedbot-v1</b> online · {self.account_mode} account · "
                      f"{sum(self.mode_of(s) != 'off' for s in self.setups)} setups active{' · DRY RUN' if self.dry else ''}\n<i>waiting for the setup.</i>")
        last_done = self.store.get("last_candle")
        rep_h, rep_m = map(int, self.cfg["telegram"]["daily_report_utc"].split(":"))
        while True:
            try:
                m1 = self.feed.m1(self.cfg["bot"]["history_days"])
                last = m1.ts.iloc[-1]
                if last.minute % 5 == 4 and str(last) != last_done:     # a 5m candle just closed
                    self.on_candle_close(m1)
                    last_done = str(last); self.store.set("last_candle", last_done)
                if not self.dry:
                    self.exe.manage()
                now = pd.Timestamp.now("UTC")
                key = f"report:{now.date()}"
                if now.hour == rep_h and now.minute >= rep_m and not self.store.get(key):
                    self.send_daily(trading_day(now - pd.Timedelta(minutes=10)))
                    self.store.set(key, "1")
                for cmd in self.tg.commands():
                    self.handle(cmd)
            except Exception as e:  # noqa: BLE001 - keep running, report the error
                log.exception("loop error")
                self.tg.send(f"tedbot-v1 error: {e}")
                time.sleep(30)
            time.sleep(self.cfg["bot"]["loop_seconds"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(ROOT / "logs" / "tedbot.log"), logging.StreamHandler()])
    Bot(a.dry_run).run()


if __name__ == "__main__":
    main()
