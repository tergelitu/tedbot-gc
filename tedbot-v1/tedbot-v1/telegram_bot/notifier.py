"""Telegram: send messages/photos and read commands. Only your chat id is answered."""
from __future__ import annotations

import logging

import requests

log = logging.getLogger("tedbot.tg")


class Telegram:
    def __init__(self, token: str, chat_id: str):
        self.base = f"https://api.telegram.org/bot{token}"
        self.chat_id = str(chat_id)
        self.offset = 0

    def send(self, text: str):
        if not text:
            return
        try:
            for chunk in [text[i:i + 3900] for i in range(0, len(text), 3900)]:
                requests.post(f"{self.base}/sendMessage", timeout=15, data={
                    "chat_id": self.chat_id, "text": chunk, "parse_mode": "HTML", "disable_web_page_preview": True})
        except Exception as e:  # noqa: BLE001
            log.warning("telegram send failed: %s", e)

    def photo(self, path, caption: str = ""):
        """Poster + caption. Captions over 1024 chars go as a follow-up text message."""
        short = caption if len(caption) <= 1024 else ""
        try:
            with open(path, "rb") as f:
                requests.post(f"{self.base}/sendPhoto", timeout=30, files={"photo": f}, data={
                    "chat_id": self.chat_id, "caption": short, "parse_mode": "HTML"})
        except Exception as e:  # noqa: BLE001
            log.warning("telegram photo failed (%s) - sending text only", e)
            short = ""
        if not short:
            self.send(caption)

    def commands(self) -> list[str]:
        try:
            r = requests.get(f"{self.base}/getUpdates", timeout=10, params={"offset": self.offset, "timeout": 0}).json()
        except Exception:  # noqa: BLE001
            return []
        out = []
        for u in r.get("result", []):
            self.offset = u["update_id"] + 1
            msg = u.get("message") or {}
            if str(msg.get("chat", {}).get("id")) == self.chat_id and msg.get("text", "").startswith("/"):
                out.append(msg["text"].strip())
        return out


class Silent:
    """Used when Telegram is not configured (backtests, dry runs)."""
    def send(self, text: str):
        print(text)

    def photo(self, path, caption: str = ""):
        print(f"[poster: {path.name if hasattr(path, 'name') else path}]")
        print(caption)

    def commands(self):
        return []
