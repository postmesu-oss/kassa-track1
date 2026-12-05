#!/usr/bin/env python3
"""Готовит крупные платежи на стенде для прогона демо.

Создаёт реальные платежи в тестовом магазине (деньги не списываются) и
записывает их в локальную базу со сроком оплаты в прошлом — чтобы прогон
`overdue` показал все три стратегии: soft, firm и escalate.

    python scripts/seed_stand_payments.py
    python scripts/seed_stand_payments.py --profile client_B

Суммы подобраны под порог профиля client_A (50 000 ₽):
  80 000 ₽ — выше порога → escalate
  45 000 ₽ — ниже порога, 5 дней просрочки → firm
   2 500 ₽ — ниже порога, 2 дня просрочки → soft
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agent import logic  # noqa: E402
from src.config import load_profile  # noqa: E402
from src.db.store import Store  # noqa: E402
from src.main import load_env  # noqa: E402
from src.mcp_client.client import YooKassaMCP  # noqa: E402

# (сумма, описание, сколько дней назад истёк срок)
PLAN = [
    (80000, "Годовая поддержка, ООО «Ромашка»", 5),
    (45000, "Внедрение, второй этап", 5),
    (2500, "Онлайн-консультация", 2),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="client_A")
    parser.add_argument("--dry-run", action="store_true", help="только показать план")
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parent.parent
    load_env(root / ".env")
    profile = load_profile(args.profile, root / "configs")
    store = Store()
    store.add_client(
        profile["id"], profile.get("name", profile["id"]), profile["profile"],
        str(profile.get("shop_id", "")), profile.get("contact_email"),
    )
    mcp = None if args.dry_run else YooKassaMCP()
    today = date.today()

    print(f"профиль: {profile['id']}, порог escalate: {profile.get('threshold_amount')} ₽\n")
    for rub, title, days_ago in PLAN:
        value = f"{rub:.2f}"
        due = (today - timedelta(days=days_ago)).isoformat()
        if args.dry_run:
            print(f"  · {rub:>7} ₽ · срок {due} · {title}")
            continue

        receipt = logic.build_receipt(
            customer_email=profile.get("contact_email"),
            items=[logic.receipt_item(title, value)],
            tax_system_code=int(profile.get("tax_system_code", 1)),
        )
        payment = mcp.create_payment(
            amount={"value": value, "currency": "RUB"},
            description=title,
            receipt=receipt,
        )
        store.add_invoice(
            client_id=profile["id"],
            kind="payment",
            mcp_id=payment["id"],
            amount_kopecks=rub * 100,
            status="pending",
            created_at=datetime.now(timezone.utc).isoformat(),
            due_date=due,
            description=title,
            pay_url=payment.get("confirmation_url"),
            receipt=receipt,
        )
        decision = logic.strategy_for(
            {"id": payment["id"], "amount": {"value": value},
             "created_at": payment.get("created_at")},
            profile, due_date=due, today=today,
        )
        print(f"  ✓ {rub:>7} ₽ · {payment['id']} · просрочка {decision['overdue_days']} дн. "
              f"→ {decision['strategy']}")
        print(f"    {payment.get('confirmation_url')}")

    print("\nготово: прогон `python -m src.main overdue` покажет все три стратегии")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
