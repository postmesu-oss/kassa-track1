"""Каналы уведомлений. Без настроек канал работает в dry-run и пишет в stdout."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SendResult:
    ok: bool
    channel: str
    detail: str = ""


class Notifier:
    channel = "console"

    def send(self, text: str, to: str | None = None) -> SendResult:
        raise NotImplementedError


class ConsoleNotifier(Notifier):
    """Резервный канал: печатает сообщение, ничего не отправляет."""

    channel = "console"

    def send(self, text: str, to: str | None = None) -> SendResult:
        print(f"[dry-run] -> {to or 'log'}: {text}")
        return SendResult(ok=True, channel=self.channel, detail="dry-run")
