"""Order execution on MT5: limit/market entries with SL+TP on the server, expiry, cancel-if-stop-first,
SL to breakeven at 50% of TP, and result logging (R, P/L) when a position closes."""
from __future__ import annotations

import logging

import pandas as pd

try:
    import MetaTrader5 as mt5
except ImportError:
    mt5 = None

from engine.core import PIP
from live.risk import trading_day

log = logging.getLogger("tedbot.exec")
MAGIC_BASE = 770000


def magic_for(setup_ids: list[str], setup_id: str) -> int:
    return MAGIC_BASE + setup_ids.index(setup_id)


class Executor:
    def __init__(self, feed, store, notify, setup_ids: list[str]):
        self.f, self.s, self.notify, self.ids = feed, store, notify, setup_ids

    def _filling(self):
        fm = self.f.info().filling_mode
        if fm & 1:
            return mt5.ORDER_FILLING_FOK
        if fm & 2:
            return mt5.ORDER_FILLING_IOC
        return mt5.ORDER_FILLING_RETURN

    def place(self, trade_id: int, setup_id: str, dr: int, entry: float, sl: float, tp: float, lots: float, comment: str):
        """Limit if price has not reached the entry yet, otherwise market. Returns (ok, ticket, msg)."""
        info, tick = self.f.info(), self.f.tick()
        d = info.digits
        magic = magic_for(self.ids, setup_id)
        market_px = tick.ask if dr == 1 else tick.bid
        reached = market_px <= entry if dr == 1 else market_px >= entry
        if reached:
            req = dict(action=mt5.TRADE_ACTION_DEAL, type=mt5.ORDER_TYPE_BUY if dr == 1 else mt5.ORDER_TYPE_SELL,
                       price=market_px, deviation=20, type_filling=self._filling())
        else:
            req = dict(action=mt5.TRADE_ACTION_PENDING, type=mt5.ORDER_TYPE_BUY_LIMIT if dr == 1 else mt5.ORDER_TYPE_SELL_LIMIT,
                       price=round(entry, d), type_filling=mt5.ORDER_FILLING_RETURN)
        req.update(symbol=self.f.symbol, volume=lots, sl=round(sl, d), tp=round(tp, d), magic=magic,
                   comment=comment[:31], type_time=mt5.ORDER_TIME_GTC)
        res = mt5.order_send(req)
        if res is None or res.retcode not in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED):
            return False, None, f"order_send failed: {getattr(res, 'retcode', None)} {getattr(res, 'comment', mt5.last_error())}"
        status = "open" if reached else "pending"
        upd = dict(status=status, order_ticket=res.order)
        if reached:
            upd.update(position_ticket=res.order, entry=res.price or market_px, opened_utc=str(pd.Timestamp.now("UTC")))
        self.s.update("trades", trade_id, **upd)
        return True, res.order, status

    def _cancel(self, order_ticket: int):
        return mt5.order_send(dict(action=mt5.TRADE_ACTION_REMOVE, order=order_ticket))

    def manage(self):
        """Run every loop: expire/cancel pendings, detect fills, move SL to BE, record closes."""
        now = pd.Timestamp.now("UTC")
        tick = self.f.tick()
        if tick is None:
            return
        orders = {o.ticket: o for o in (mt5.orders_get(symbol=self.f.symbol) or [])}
        positions = {p.ticket: p for p in (mt5.positions_get(symbol=self.f.symbol) or [])}
        by_order = {}
        for p in positions.values():
            by_order[p.identifier] = p
        for t in self.s.rows("SELECT * FROM trades WHERE status IN ('pending','open')"):
            if t["status"] == "pending":
                if t["order_ticket"] in orders:
                    px = tick.bid if t["dir"] == 1 else tick.ask
                    stop_first = px <= t["sl"] if t["dir"] == 1 else px >= t["sl"]
                    if pd.Timestamp(t["expires_utc"]) < now or stop_first:
                        self._cancel(t["order_ticket"])
                        self.s.update("trades", t["id"], status="cancelled", result="expired" if not stop_first else "stop-before-fill")
                    continue
                p = by_order.get(t["order_ticket"])
                if p is not None:   # filled
                    self.s.update("trades", t["id"], status="open", position_ticket=p.ticket, entry=p.price_open,
                                  opened_utc=str(now))
                    self.notify.filled(t, p.price_open)
                    continue
                self._record_close(t, now)     # filled and already closed between loops
                continue
            p = positions.get(t["position_ticket"])
            if p is None:
                self._record_close(t, now)
                continue
            if not t["be_moved"]:
                px = tick.bid if t["dir"] == 1 else tick.ask
                hit = px >= t["be"] if t["dir"] == 1 else px <= t["be"]
                if hit:
                    r = mt5.order_send(dict(action=mt5.TRADE_ACTION_SLTP, position=p.ticket, symbol=self.f.symbol,
                                            sl=p.price_open, tp=p.tp))
                    if r is not None and r.retcode == mt5.TRADE_RETCODE_DONE:
                        self.s.update("trades", t["id"], be_moved=1, sl=p.price_open)

    def _record_close(self, t, now):
        ticket = t["position_ticket"] or t["order_ticket"]
        deals = mt5.history_deals_get(position=ticket) or []
        outs = [d for d in deals if d.entry == mt5.DEAL_ENTRY_OUT]
        if not outs:
            if not deals:
                self.s.update("trades", t["id"], status="cancelled", result="not filled")
            return
        exit_px = outs[-1].price
        pnl = sum(d.profit + d.commission + d.swap for d in deals)
        entry = [d.price for d in deals if d.entry == mt5.DEAL_ENTRY_IN][0] if any(d.entry == mt5.DEAL_ENTRY_IN for d in deals) else t["entry"]
        r = t["dir"] * (exit_px - entry) / t["risk_price"]
        result = "tp" if r > 0.5 else ("be" if abs(r) <= 0.15 else ("sl" if r < -0.5 else "manual"))
        self.s.update("trades", t["id"], status="closed", exit=exit_px, r=round(r, 3), pnl=round(pnl, 2),
                      result=result, closed_utc=str(now), entry=entry)
        self.notify.closed(t, result, r, pnl)
