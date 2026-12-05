"""Необязательный LLM-слой: переписать напоминание, не меняя факты.

Без ``LLM_API_KEY`` модуль возвращает исходный шаблон — агент остаётся
работоспособным, а тесты не зависят от сети.
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

PROMPTS = Path(__file__).with_name("prompts")


def is_enabled() -> bool:
    return bool(os.environ.get("LLM_API_KEY"))


def rewrite_reminder(template: str, tone: str = "friendly") -> str:
    """Просит модель переписать текст. При любой ошибке — исходный шаблон."""
    if not is_enabled():
        return template
    base_url = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com").rstrip("/")
    model = os.environ.get("LLM_MODEL", "deepseek-chat")
    system = (PROMPTS / "generate_reminder.md").read_text(encoding="utf-8")
    payload = {
        "model": model,
        "temperature": 0.3,
        "max_tokens": 400,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": f"Тон: {tone}\n\nИсходное напоминание:\n{template}"},
        ],
    }
    request = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {os.environ['LLM_API_KEY']}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode())
        text = data["choices"][0]["message"]["content"].strip()
        return text or template
    except Exception:  # noqa: BLE001 — LLM не должен ломать основной поток
        return template
