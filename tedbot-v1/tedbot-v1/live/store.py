"""SQLite store: every signal (taken or skipped, with the reason) and every trade."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts_utc TEXT, trading_day TEXT, session TEXT, setup_id TEXT, mode TEXT,
  dir INTEGER, kind TEXT, entry REAL, sl REAL, tp REAL, be REAL, risk_pips REAL,
  status TEXT, reason TEXT, order_ticket INTEGER
);
CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  signal_id INTEGER, setup_id TEXT, mode TEXT, dir INTEGER, lots REAL,
  order_ticket INTEGER, position_ticket INTEGER,
  entry REAL, sl REAL, tp REAL, be REAL, risk_price REAL,
  status TEXT,                 -- pending | open | closed | cancelled
  be_moved INTEGER DEFAULT 0,
  opened_utc TEXT, closed_utc TEXT, trading_day TEXT, session TEXT,
  exit REAL, result TEXT, r REAL, pnl REAL, expires_utc TEXT
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


class Store:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def insert(self, table: str, **row) -> int:
        cols = ",".join(row); qs = ",".join("?" * len(row))
        cur = self.db.execute(f"INSERT INTO {table} ({cols}) VALUES ({qs})", list(row.values()))
        self.db.commit()
        return cur.lastrowid

    def update(self, table: str, id_: int, **row):
        sets = ",".join(f"{k}=?" for k in row)
        self.db.execute(f"UPDATE {table} SET {sets} WHERE id=?", [*row.values(), id_])
        self.db.commit()

    def df(self, sql: str, *args) -> pd.DataFrame:
        return pd.read_sql_query(sql, self.db, params=args)

    def rows(self, sql: str, *args):
        return self.db.execute(sql, args).fetchall()

    def get(self, k: str, default=None):
        r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default

    def set(self, k: str, v):
        self.db.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))
        self.db.commit()
