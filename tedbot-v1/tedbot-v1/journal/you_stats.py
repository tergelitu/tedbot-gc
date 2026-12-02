"""'You' column: your own results per setup, from the TedJournal export (trades_rows CSV).
Each journal trade is tagged from its notes with the same keyword rules as the dashboard."""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

TAGS = {
    "NWOG": r"nwog", "NDOG": r"ndog", "POC": r"\bpoc", "OB": r"\bob\b|order block", "FVG": r"fvg",
    "Breaker": r"breaker", "Structure break": r"structure|sturcture|\bbos\b|\blaa\b|choc|internal",
    "Liq sweep": r"liq|sweep|pdh|pdl|pwl|london high|asia high|london close high|equal low",
    "HTF zone": r"1h|15m", "Range break": r"range zadar",
}


def load(path: str) -> pd.DataFrame:
    if not Path(path).exists():
        return pd.DataFrame()
    j = pd.read_csv(path)
    note = j["notes"].fillna("").str.lower()
    for k, rx in TAGS.items():
        j[k] = note.str.contains(rx, regex=True)
    j["r"] = pd.to_numeric(j.net_pip, errors="coerce") / pd.to_numeric(j.sl_pip, errors="coerce")
    return j


def stats_for(j: pd.DataFrame, concepts: list[str]) -> dict:
    if j.empty:
        return {"n": 0}
    m = pd.Series(True, index=j.index)
    for c in concepts:
        m &= j[c]
    t = j[m]
    if t.empty:
        return {"n": 0}
    return {"n": int(len(t)), "win_rate": round(float((t.result == "tp").mean() * 100)), "avg_r": round(float(t.r.mean()), 2)}
