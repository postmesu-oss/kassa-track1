"""Telegram через Bot API (без сторонних библиотек)."""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

from .base import Notifier, SendResult


class TelegramNotifier(Notifier):
    channel = "telegram"

    def __init__(self, token: str | None = None, chat_id: str | None = None, dry_run: bool | None = None) -> None:
        self.token = token or os.environ.get("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID", "")
        self.dry_run = (not self.token or not self.chat_id) if dry_run is None else dry_run

    def send(self, text: str, to: str | None = None) -> SendResult:
        chat_id = to or self.chat_id
        if self.dry_run:
            print(f"[dry-run telegram] -> {chat_id}: {text}")
            return SendResult(ok=True, channel=self.channel, detail="dry-run: нет TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID")
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        data = urllib.parse.urlencode({"chat_id": chat_id, "text": text, "parse_mode": "HTML"}).encode()
        request = urllib.request.Request(url, data=data, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                payload = json.loads(response.read().decode())
            return SendResult(ok=bool(payload.get("ok")), channel=self.channel, detail=str(payload.get("description", "")))
        except Exception as exc:  # noqa: BLE001 — сеть может падать по-разному
            return SendResult(ok=False, channel=self.channel, detail=str(exc))
