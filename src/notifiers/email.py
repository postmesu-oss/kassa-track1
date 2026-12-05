"""Email через SMTP (стандартная библиотека)."""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage

from .base import Notifier, SendResult


class EmailNotifier(Notifier):
    channel = "email"

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        user: str | None = None,
        password: str | None = None,
        sender: str | None = None,
        dry_run: bool | None = None,
    ) -> None:
        self.host = host or os.environ.get("SMTP_HOST", "")
        self.port = int(port or os.environ.get("SMTP_PORT", "587"))
        self.user = user or os.environ.get("SMTP_USER", "")
        self.password = password or os.environ.get("SMTP_PASSWORD", "")
        self.sender = sender or os.environ.get("SMTP_FROM", "kassa@example.com")
        self.dry_run = (not self.host) if dry_run is None else dry_run

    def send(self, text: str, to: str | None = None, subject: str = "Напоминание об оплате") -> SendResult:
        if not to:
            return SendResult(ok=False, channel=self.channel, detail="не указан получатель")
        if self.dry_run:
            print(f"[dry-run email] -> {to} | {subject} | {text}")
            return SendResult(ok=True, channel=self.channel, detail="dry-run: нет SMTP_HOST")
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = to
        message["Subject"] = subject
        message.set_content(text)
        try:
            with smtplib.SMTP(self.host, self.port, timeout=20) as smtp:
                smtp.starttls()
                if self.user:
                    smtp.login(self.user, self.password)
                smtp.send_message(message)
            return SendResult(ok=True, channel=self.channel)
        except Exception as exc:  # noqa: BLE001
            return SendResult(ok=False, channel=self.channel, detail=str(exc))
