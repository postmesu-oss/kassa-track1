"""Загрузка профилей клиентов (``configs/*.yaml``).

Полноценный YAML не нужен: профиль — плоский набор ключей. Если в окружении
есть PyYAML, используется он; иначе — встроенный мини-парсер.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

DEFAULT_DIR = Path(os.environ.get("CONFIGS_DIR", "configs"))


def load_profile(name_or_path: str, configs_dir: Path | None = None) -> dict[str, Any]:
    path = Path(name_or_path)
    if not path.suffix:
        path = (configs_dir or DEFAULT_DIR) / f"{name_or_path}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Профиль не найден: {path}")
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text) or {}
    except ModuleNotFoundError:
        data = _parse_simple_yaml(text)
    data.setdefault("profile", path.stem)
    return data


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    """Плоский ``key: value`` + комментарии. Вложенность не поддерживается."""
    data: dict[str, Any] = {}
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip() or line.lstrip().startswith("#") or line.lstrip().startswith("-"):
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if key.startswith((" ", "\t")):
            continue
        data[key] = _cast(value)
    return data


def _cast(value: str) -> Any:
    if value == "" or value == "~" or value.lower() == "null":
        return None
    if value.lower() in {"true", "yes"}:
        return True
    if value.lower() in {"false", "no"}:
        return False
    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
        return value[1:-1]
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value
