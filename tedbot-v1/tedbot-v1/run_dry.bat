@echo off
cd /d %~dp0
call .venv\Scripts\activate
python -m live.main --dry-run
pause
