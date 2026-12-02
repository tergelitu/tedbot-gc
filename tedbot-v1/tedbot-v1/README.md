<p align="center">
  <img src="brand\banner.png" alt="tedbot-v1" width="900">
</p>

## Overview

tedbot-v1 trades a set of XAUUSD setups on MetaTrader 5 and reports every signal, trade and daily result to Telegram.
The same signal engine is used by the backtest and the live bot, so the live bot trades exactly what was tested.

- **Engine**: one codebase for backtest and live. Parity test: 99.5% identical signals.
- **Setups**: 19 active setups (all in `demo`), 1 disabled. Each has its own mode (`live`, `demo`, `alert`, `off`).
- **Risk**: fixed % risk per trade, SL 20–150 pips, max 2 trades per session and 5 per day, -3R daily and -6R weekly stop, spread and news filter, SL/TP held on the broker server.
- **Telegram**: trade alerts, fill and close messages, daily report, commands.
- **Demo first**: every setup starts in `demo`. Real money requires setup mode `live`, `risk.allow_live: true` and a real MT5 account.

## Backtest

Dukascopy XAUUSD M1, January 2023 to November 2026, with the same rules the live bot uses.
A setup passes when its average R is positive in every year from 2023 to 2026, it has at least 100 trades, and it stays positive at 6 pips cost per trade.

| Setup | Entry | Filters | Mode | TP | Trades | Win % | Avg R | 2023–25 | 2026 | Result |
|---|---|---|---|---|---|---|---|---|---|---|
| ICT 2022 + POC | ICT 2022 model (no sweep) | +poc shift, killzone | demo | 4R | 154 | 24.7 | +0.29 | +0.24 | +0.52 | Pass |
| POC + Structure | POC shift + structure (BOS) | killzone, daily bias | demo | 5R | 384 | 15.4 | +0.08 | +0.09 | +0.05 | Pass |
| Liq sweep + OB | OB (BOS) | +liq sweep, killzone | demo | 5R | 151 | 19.2 | +0.17 | +0.25 | -0.03 | Near pass |
| NDOG | NDOG | — | demo | 4R | 105 | 23.8 | +0.18 | +0.66 | -0.47 | Fail |
| FVG + HTF zone + POC | FVG 1h | +poc shift | demo | 5R | 260 | 14.2 | +0.08 | +0.09 | -0.03 | Fail |
| OB + Structure | OB (CHoCH) | +bos, daily bias | demo | 4R | 25 | 20.0 | +0.05 | +0.09 | +0.00 | Fail |
| FVG + HTF zone | FVG 1h | — | demo | 5R | 558 | 14.5 | +0.05 | +0.06 | -0.05 | Fail |
| FVG + Structure | FVG 5m | +bos, daily bias | demo | 5R | 1408 | 16.0 | +0.02 | +0.00 | +0.07 | Fail |
| Liq sweep + Structure | Liq sweep | +bos | demo | 5R | 209 | 16.3 | +0.02 | +0.08 | -0.15 | Fail |
| FVG + POC | FVG 5m | +poc shift, daily bias | demo | 4R | 1635 | 18.2 | -0.02 | -0.04 | +0.01 | Fail |
| FVG | FVG 5m | — | demo | 5R | 3523 | 15.2 | -0.03 | -0.03 | -0.06 | Fail |
| Liq sweep + POC | POC retest (BOS) | +liq sweep, daily bias | demo | 2R | 123 | 30.1 | -0.05 | -0.04 | -0.06 | Fail |
| POC | POC retest (BOS) | — | demo | 5R | 1986 | 14.0 | -0.09 | -0.04 | -0.20 | Fail |
| NWOG | NWOG | — | demo | 2R | 132 | 26.5 | -0.10 | -0.07 | -0.37 | Fail |
| Liq sweep | Liq sweep | daily bias | demo | 3R | 841 | 19.7 | -0.13 | -0.17 | -0.02 | Fail |
| OB | OB (BOS) | daily bias | demo | 5R | 1142 | 13.8 | -0.15 | -0.11 | -0.20 | Fail |
| Breaker + POC | Breaker | +poc shift | demo | 4R | 858 | 15.5 | -0.18 | -0.20 | -0.16 | Fail |
| Breaker + FVG + HTF | Breaker | +htf fvg, daily bias | demo | 4R | 89 | 15.7 | -0.19 | +0.21 | -0.51 | Fail |
| Breaker | Breaker | daily bias | demo | 4R | 1056 | 13.0 | -0.30 | -0.29 | -0.30 | Fail |
| Structure break | Structure (BOS) | — | off | 5R | 1843 | 15.0 | +0.02 | +0.06 | -0.09 | Off |

Avg R is per trade after 4 pips cost. 2023–25 is the build period, 2026 the hold-out. Every setup except Structure break runs on the demo account.

Full results: `data/backtest_stats.json`. Rerun with `python -m backtest.run_backtest`.

Backtest results are not a guarantee of future performance. Run every setup on demo for 4–8 weeks before using real money.

## Project structure

```
tedbot-v1/
├── brand/          avatar, banner, posters (png and svg)
├── config/
│   ├── settings.yaml   risk, sessions (UTC-5), limits, news filter, report time
│   ├── setups.yaml     setup definitions and modes
│   └── .env.example    template for credentials
├── engine/         signal engine (core.py) and trade simulation (sim.py)
├── backtest/       run_backtest.py
├── live/           main loop, MT5 feed, executor, risk, news filter, SQLite store
├── telegram_bot/   messages, reports, commands
├── journal/        your own results from the TedJournal export
├── monitoring/     parity test (live vs backtest signals)
├── tools/          get_chat_id.py
├── tests/          report and poster checks
├── data/           backtest_stats.json, journal export, bot database
└── logs/
```

## Setup

### 1. Install

Requires Windows and Python 3.11.

```bash
cd tedbot-v1
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### 2. MetaTrader 5

1. Log into a demo account in MetaTrader 5 and keep the terminal running.
2. Find the exact gold symbol in Market Watch (for example `XAUUSD`, `XAUUSDm` or `GOLD`) and set it in `config/settings.yaml` under `bot.symbol`.
3. In MT5 go to Tools > Options > Expert Advisors and enable "Allow algorithmic trading".

### 3. Telegram

1. Open @BotFather, send `/newbot` and copy the token.
2. Send `/setuserpic` and upload `brand/avatar-telegram.png`.
3. Send any message to your bot, then run `python -m tools.get_chat_id <TOKEN>` to get your chat id.

### 4. Credentials

```bash
copy config\.env.example config\.env
```

Fill in `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER`, `TELEGRAM_TOKEN` and `TELEGRAM_CHAT_ID`. This file is excluded from git.

### 5. Backtest and parity test (optional)

```bash
python -m backtest.run_backtest --data data/xauusd-m1-bid-2023-01-01-2026-11-21.csv
python -m monitoring.parity_test --data data/xauusd-m1-bid-2023-01-01-2026-11-21.csv --days 2
```

### 6. Run

```bash
python -m tests.test_reports     # preview Telegram messages, no MT5 needed
python -m live.main --dry-run    # live signals to Telegram, no orders
python -m live.main              # demo trading
```

`run_dry.bat` and `run_demo.bat` do the same on Windows. For 24/5 operation, run MT5 and the bot on a Windows VPS.

## Telegram commands

| Command | Description |
|---|---|
| `/status` | Bot state, account, balance, open trades, spread |
| `/report` | Daily report for the current day |
| `/setups` | All setups with mode, backtest and demo results |
| `/stop`, `/start` | Halt or resume new entries. Open trades keep their SL/TP. |
| `/mode <setup_id> <live\|demo\|alert\|off>` | Change the mode of one setup |

## Publishing to GitHub

```bash
git init
git add .
git commit -m "tedbot-v1"
git branch -M main
git remote add origin https://github.com/<user>/tedbot-v1.git
git push -u origin main
```

`.gitignore` excludes `config/.env`, journal and price data, the SQLite database and logs. Keep the repository private.
