"""Print the chat id of whoever last messaged your bot:  python -m tools.get_chat_id <TOKEN>"""
import sys

import requests

r = requests.get(f"https://api.telegram.org/bot{sys.argv[1]}/getUpdates", timeout=15).json()
ids = {u["message"]["chat"]["id"]: u["message"]["chat"].get("first_name", "") for u in r.get("result", []) if "message" in u}
print(ids or "No messages yet - send any message to your bot first, then run again.")
