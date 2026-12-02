"""Checks every moment has its poster file and prints the mapping:  python -m tests.test_posters"""
from telegram_bot.reports import POSTER, daily_poster

for moment, path in POSTER.items():
    assert path.exists(), f"missing poster for {moment}: {path}"
    print(f"{moment:<11} -> {path.name}")
assert daily_poster(None, 0).name.startswith("03")
assert daily_poster(-1.2, 3).name.startswith("04")
assert daily_poster(2.5, 2).name.startswith("01")
print("all posters present, daily mapping OK")
