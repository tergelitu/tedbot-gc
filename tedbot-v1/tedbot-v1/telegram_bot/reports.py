"""tedbot-v1 message templates: trade alerts, daily report, /setups, /status.
Style: numbers first, stacked lines (reads well on a phone), one emoji per meaning."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from engine.core import ET, PIP
from journal import you_stats

BRAND = "<b>tedbot-v1</b>"
POSTERS = Path(__file__).resolve().parents[1] / "brand" / "posters"
POSTER = {                                   # which poster goes with which moment
    "new_trade": POSTERS / "01-reads-the-chart.png",          # order placed
    "win_day": POSTERS / "01-reads-the-chart.png",            # daily report, day > 0R
    "you_decide": POSTERS / "02-one-eye-on-the-market.png",   # alert-mode signal
    "filled": POSTERS / "02-one-eye-on-the-market.png",       # trade running
    "online": POSTERS / "03-waiting-for-the-setup.png",       # bot started
    "quiet_day": POSTERS / "03-waiting-for-the-setup.png",    # daily report, no trades
    "loss": POSTERS / "04-minus-1r-back-tomorrow.png",        # SL hit
    "loss_day": POSTERS / "04-minus-1r-back-tomorrow.png",    # daily report, day < 0R
}


def daily_poster(day_r: float | None, n: int) -> Path:
    if not n:
        return POSTER["quiet_day"]
    return POSTER["loss_day"] if day_r < 0 else (POSTER["win_day"] if day_r > 0 else POSTER["quiet_day"])
RES = {"tp": "TP", "sl": "SL", "be": "BE", "manual": "Closed"}


def _r(v) -> str:
    return "—" if v is None else f"{v:+.2f}R"


def _line(label: str, st: dict | None) -> str:
    if not st or not st.get("n"):
        return f"   {label:<9}—"
    return f"   {label:<9}{st.get('win_rate', 0):.0f}% · {st.get('avg_r', 0):+.2f} ({st['n']})"


def _db_stats(df: pd.DataFrame) -> dict:
    if df.empty:
        return {"n": 0}
    return {"n": len(df), "win_rate": (df.result == "tp").mean() * 100, "avg_r": df.r.mean()}


class Reports:
    def __init__(self, store, setups: list[dict], cfg: dict, root: Path):
        self.s, self.setups, self.cfg, self.root = store, setups, cfg, root
        p = root / "data" / "backtest_stats.json"
        self.bt = json.load(open(p))["setups"] if p.exists() else {}
        self.journal = you_stats.load(str(root / cfg["journal"]["csv"]))

    # ---------------------------------------------------------------- alerts
    def new_trade(self, setup: dict, mode: str, dr: int, kind: str, entry, sl, tp, be, lots, session, why: str) -> str:
        risk_p = abs(entry - sl) / PIP
        bt = self.bt.get(setup["id"], {}).get("all", {})
        you = you_stats.stats_for(self.journal, setup["concepts"])
        now_et = pd.Timestamp.now("UTC").tz_convert(None) - ET
        return (f"{BRAND} · NEW TRADE ({mode})\n"
                f"<b>{'BUY' if dr == 1 else 'SELL'} XAUUSD</b> · {setup['name']}\n"
                f"{session.title()} · {now_et:%H:%M} UTC-5\n\n"
                f"<code>Entry  {entry:.2f}  ({kind})\n"
                f"SL     {sl:.2f}  ({risk_p:.0f} pips · 1R)\n"
                f"TP     {tp:.2f}  ({setup['tp_r']}R)\n"
                f"BE at  {be:.2f}\n"
                f"Lot    {lots}  ({self.cfg['risk']['risk_per_trade_pct']}% risk)</code>\n\n"
                f"Why: {why}\n"
                f"Odds: You {you.get('win_rate', '—')}% ({you.get('n', 0)}) · Backtest {bt.get('win_rate', '—')}% · {_r(bt.get('avg_r'))}")

    def skipped(self, setup: dict, reason: str) -> str:
        return f"{BRAND} · skipped <b>{setup['name']}</b>\n{reason}"

    # ---------------------------------------------------------------- daily report
    def daily(self, day: str) -> str:
        t = self.s.df("SELECT * FROM trades WHERE trading_day=? AND status='closed' ORDER BY closed_utc", day)
        allc = self.s.df("SELECT * FROM trades WHERE status='closed'")
        w, l, b = (t.result == "tp").sum(), (t.result == "sl").sum(), (t.result == "be").sum()
        lines = [f"{BRAND} · Daily Report", f"{pd.Timestamp(day):%a %d %b %Y} · XAUUSD", "--------------------"]
        lines.append(f"<b>TODAY  {t.r.sum():+.1f}R</b>   {w}W · {l}L · {b}BE" if len(t) else "TODAY  no closed trades")
        for mode in ("demo", "live"):
            mt = t[t["mode"] == mode]
            lines.append(f"{'Demo' if mode == 'demo' else 'Live'}   {mt.pnl.sum():+,.2f} · {mt.r.sum():+.1f}R" if len(mt)
                         else f"{'Demo' if mode == 'demo' else 'Live'}   no trades")
        if len(t):
            lines += ["", "<b>TRADES TODAY</b>"]
            names = {s["id"]: s["name"] for s in self.setups}
            for i, r in enumerate(t.itertuples(), 1):
                et = pd.Timestamp(r.opened_utc).tz_convert(None) - ET if r.opened_utc else None
                lines.append(f"{i} · {et:%H:%M} {str(r.session).title()} · {'BUY' if r.dir == 1 else 'SELL'}" if et is not None else f"{i}")
                lines.append(f"   {names.get(r.setup_id, r.setup_id)}  ({r.mode})")
                lines.append(f"   {RES.get(r.result, r.result)}  {r.r:+.1f}R")
        lines += ["", "<b>SETUP SCORECARD</b>", "<i>win% · avg R · (trades)</i>"]
        shown = 0
        passed = lambda s: bool(self.bt.get(s["id"], {}).get("gate", {}).get("passed"))
        order = sorted(self.setups, key=lambda s: (s["mode"] == "off", not passed(s),
                                                   -len(allc[allc.setup_id == s["id"]])))
        for s in order:
            if s["mode"] == "off" or shown >= 6:
                continue
            shown += 1
            dot = "· backtest pass" if passed(s) else "· backtest fail"
            lines.append(f"\n<b>{s['name']}</b>  {s['mode'].upper()} {dot}")
            lines.append("<code>" + "\n".join([
                _line("You", you_stats.stats_for(self.journal, s["concepts"])),
                _line("Backtest", self.bt.get(s["id"], {}).get("all")),
                _line("Demo", _db_stats(allc[(allc.setup_id == s["id"]) & (allc["mode"] == "demo")])),
                _line("Live", _db_stats(allc[(allc.setup_id == s["id"]) & (allc["mode"] == "live")])),
            ]) + "</code>")
        rest = sum(1 for s in self.setups if s["mode"] != "off") - shown
        if rest > 0:
            lines.append(f"… {rest} more · /setups for all")
        warn = self._warnings(day, allc)
        if warn:
            lines += ["", "<b>WATCH</b>", *warn]
        d = pd.Timestamp(day)
        wk = allc[pd.to_datetime(allc.trading_day) >= d - pd.Timedelta(days=d.weekday())]
        mo = allc[pd.to_datetime(allc.trading_day) >= d.replace(day=1)]
        lines += ["", f"Week: {wk.r.sum():+.1f}R · Month: {mo.r.sum():+.1f}R", "--------------------",
                  "/status  /setups  /stop  /start  /mode"]
        return "\n".join(lines)

    def _warnings(self, day: str, allc: pd.DataFrame) -> list[str]:
        out = []
        for s in self.setups:
            d = allc[(allc.setup_id == s["id"]) & (allc["mode"] == "demo")]
            bt = self.bt.get(s["id"], {}).get("all", {})
            if len(d) >= 5 and bt.get("avg_r") is not None and d.r.mean() < bt["avg_r"] - 0.5:
                out.append(f"• {s['name']}: demo {d.r.mean():+.2f}R vs backtest {bt['avg_r']:+.2f}R ({len(d)} trades)")
        sk = self.s.df("SELECT reason, COUNT(*) c FROM signals WHERE trading_day=? AND status='skipped' GROUP BY reason", day)
        for r in sk.itertuples():
            out.append(f"• skipped {r.c}× – {r.reason}")
        return out[:6]

    def setups_list(self) -> str:
        allc = self.s.df("SELECT * FROM trades WHERE status='closed'")
        lines = [f"{BRAND} · all setups", "<i>Backtest avg R · Demo avg R (trades)</i>"]
        for s in self.setups:
            bt = self.bt.get(s["id"], {}).get("all", {})
            d = allc[(allc.setup_id == s["id"]) & (allc["mode"] == "demo")]
            lines.append(f"<code>{s['id']:<20}</code> {s['mode']:<5} BT {_r(bt.get('avg_r'))} · Demo "
                         f"{(_r(d.r.mean()) + f' ({len(d)})') if len(d) else '—'}")
        return "\n".join(lines)


class Notify:
    """Small adapter the executor calls on fills/closes."""
    def __init__(self, tg, names: dict):
        self.tg, self.names = tg, names

    def filled(self, t, price):
        self.tg.photo(POSTER["filled"], f"{BRAND} · filled {'BUY' if t['dir'] == 1 else 'SELL'} {self.names.get(t['setup_id'])} @ {price:.2f} ({t['mode']})\n<i>one eye on the market.</i>")

    def closed(self, t, result, r, pnl):
        text = f"{BRAND} · {RES.get(result, result)} <b>{r:+.2f}R</b> ({pnl:+,.2f})\n{self.names.get(t['setup_id'])} · {t['mode']}"
        if result == "sl" or r < -0.5:
            self.tg.photo(POSTER["loss"], text + "\n<i>-1R. back tomorrow.</i>")
        else:
            self.tg.send(text)
