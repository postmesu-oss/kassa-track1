#!/usr/bin/env python3
"""Готовит тестовые счета в локальной базе (без вызовов ЮKassa).

    python scripts/seed_test_payments.py --count 3
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.main import load_env  # noqa: E402
from src.main import main as cli_main  # noqa: E402


def run(count: int, client: str) -> int:
    load_env(Path(__file__).resolve().parent.parent / ".env")
    return cli_main(["--mock", "seed", "--client", client, "--count", str(count)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--client", default="client_A")
    args = parser.parse_args()
    raise SystemExit(run(args.count, args.client))
