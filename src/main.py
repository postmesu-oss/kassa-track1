"""Точка входа: CLI агента сбора платежей.

Примеры:
    python -m src.main smoke
    python -m src.main invoice --client client_A --amount 2500 --due 2026-12-20
    python -m src.main sync
    python -m src.main reminders --send
    python -m src.main charge --dry-run
    python -m src.main status
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .agent import logic, pipeline
from .config import load_profile
from .db.store import Store
from .mcp_client.client import MockYooKassa, YooKassaMCP
from .notifiers.base import ConsoleNotifier
from .notifiers.email import EmailNotifier
from .notifiers.telegram import TelegramNotifier
from .scheduler import jobs

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_env(path: str | Path = ".env") -> None:
    """Подхватывает .env, не перетирая уже заданные переменные окружения."""
    file = Path(path)
    if not file.exists():
        return
    for raw in file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def build_runtime(use_mock: bool = False) -> tuple[Store, object]:
    store = Store(os.environ.get("DB_PATH", "./data/kassa.db"))
    mcp = MockYooKassa() if use_mock else YooKassaMCP()
    return store, mcp


def ensure_client(store: Store, profile_name: str) -> dict:
    profile = load_profile(profile_name, REPO_ROOT / "configs")
    client_id = profile["id"]
    store.add_client(
        client_id,
        profile.get("name", client_id),
        profile["profile"],
        str(profile.get("shop_id", "")),
        profile.get("contact_email"),
        profile.get("contact_phone"),
    )
    return profile


def cmd_smoke(args: argparse.Namespace) -> int:
    store, mcp = build_runtime(args.mock)
    profile = ensure_client(store, args.client)
    amount = {"value": f"{args.amount:.2f}", "currency": "RUB"}
    receipt = logic.build_receipt(
        customer_email=profile.get("contact_email"),
        items=[logic.receipt_item("Тестовая услуга", amount["value"])],
        tax_system_code=int(profile.get("tax_system_code", 1)),
    )
    payment = mcp.create_payment(amount=amount, description="Smoke test", receipt=receipt)
    store.add_invoice(
        client_id=profile["id"],
        kind="payment",
        mcp_id=payment["id"],
        amount_kopecks=int(round(args.amount * 100)),
        status=payment["status"],
        created_at=payment.get("created_at") or datetime.now(timezone.utc).isoformat(),
        description="Smoke test",
        pay_url=payment.get("confirmation_url"),
        receipt=receipt,
    )
    print(f"✓ платёж {payment['id']} — {payment['status']}")
    print(f"  ссылка: {payment.get('confirmation_url')}")
    return 0


def cmd_invoice(args: argparse.Namespace) -> int:
    store, mcp = build_runtime(args.mock)
    profile = ensure_client(store, args.client)
    value = f"{args.amount:.2f}"
    amount = {"value": value, "currency": "RUB"}
    receipt = logic.build_receipt(
        customer_email=profile.get("contact_email"),
        items=[logic.receipt_item(args.description, value)],
        tax_system_code=int(profile.get("tax_system_code", 1)),
    )
    invoice = mcp.create_invoice(
        amount=amount,
        cart=[{"description": args.description, "price": amount, "quantity": 1}],
        expires_at=f"{args.due}T23:59:59Z",
        description=args.description,
        receipt=receipt,
    )
    store.add_invoice(
        client_id=profile["id"],
        kind="invoice",
        mcp_id=invoice["id"],
        amount_kopecks=int(round(args.amount * 100)),
        status=invoice["status"],
        created_at=datetime.now(timezone.utc).isoformat() + "Z",
        due_date=args.due,
        description=args.description,
        pay_url=invoice.get("url"),
        receipt=receipt,
    )
    print(f"✓ счёт {invoice['id']} — {invoice['status']}")
    print(f"  ссылка: {invoice.get('url')}")
    print(f"  оплатить до: {invoice.get('expires_at')}")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    store, mcp = build_runtime(args.mock)
    changed = jobs.sync_statuses(store, mcp)
    print(f"обновлено статусов: {len(changed)}")
    for item in changed:
        print(f"  {item['invoice']}: {item['from']} → {item['to']}")
    return 0


def cmd_reminders(args: argparse.Namespace) -> int:
    store, _ = build_runtime(args.mock)
    profile = load_profile(args.client, REPO_ROOT / "configs")
    queue = jobs.build_reminder_queue(
        store, interval_days=int(profile.get("reminder_interval_days", 3)),
        tone=profile.get("reminder_tone", "friendly"),
    )
    print(f"в очереди напоминаний: {len(queue)}")
    if not args.send:
        for item in queue:
            print(f"\n--- {item['invoice_id']} ({item['kind']}) ---\n{item['text']}")
        return 0
    notifiers = [ConsoleNotifier(), EmailNotifier(), TelegramNotifier()]
    results = jobs.send_reminders(
        store, queue, notifiers,
        tone=profile.get("reminder_tone", "friendly"),
        use_llm=not args.no_llm,
    )
    for result in results:
        mark = "✓" if result["ok"] else "✗"
        print(f"  {mark} {result['channel']}: {result['invoice_id']} {result['detail']}")
    return 0


def cmd_charge(args: argparse.Namespace) -> int:
    store, mcp = build_runtime(args.mock)
    results = jobs.charge_due_subscriptions(store, mcp, dry_run=args.dry_run)
    print(f"списаний: {len(results)}")
    for item in results:
        print(f"  {item}")
    return 0


def cmd_refund(args: argparse.Namespace) -> int:
    store, mcp = build_runtime(args.mock)
    invoice = store.get_invoice_by_mcp_id(args.mcp_id)
    if not invoice:
        print(f"✗ платёж {args.mcp_id} не найден в локальной базе", file=sys.stderr)
        return 1
    amount_kopecks = int(round(args.amount * 100))
    already = store.refunded_kopecks(invoice["id"])
    try:
        # на стенде возврат может быть создан и вне агента — сверяемся с ЮKassa
        remote = mcp.get_refunds(payment_id=args.mcp_id, limit=100).get("items", [])
        remote_succeeded = sum(
            int(round(float(item["amount"]["value"]) * 100))
            for item in remote
            if item.get("status") == "succeeded"
        )
        already = max(already, remote_succeeded)
    except Exception:  # noqa: BLE001 — без сети остаёмся на локальных данных
        pass
    available = invoice["amount_kopecks"] - already
    if amount_kopecks > available:
        print(f"✗ остаток к возврату: {available / 100:.2f} ₽", file=sys.stderr)
        return 1
    remaining = available - amount_kopecks
    if 0 < remaining <= 100:
        print(
            f"✗ после частичного возврата останется {remaining / 100:.2f} ₽, "
            "а стенд требует остаток больше 1 ₽ — доступен только полный возврат "
            f"на {available / 100:.2f} ₽",
            file=sys.stderr,
        )
        return 1
    value = f"{args.amount:.2f}"
    receipt = logic.build_receipt(
        customer_email=args.email,
        items=[logic.receipt_item(args.description, value)],
    )
    refund = mcp.create_refund(
        payment_id=args.mcp_id,
        amount={"value": value, "currency": "RUB"},
        description=args.description,
        receipt=receipt,
    )
    store.add_refund(invoice["id"], refund["id"], amount_kopecks,
                     refund.get("created_at") or datetime.now(timezone.utc).isoformat(), args.description)
    print(f"✓ возврат {refund['id']} — {refund['status']} на {value} ₽")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    store, _ = build_runtime(args.mock)
    invoices = store.list_invoices()
    if not invoices:
        print("пока пусто: ни одного счёта")
        return 0
    print(f"{'ID':<18}{'КЛИЕНТ':<14}{'СУММА':>10}  {'СТАТУС':<10}{'СРОК':<12}{'MCP ID'}")
    for invoice in invoices:
        print(
            f"{invoice['id']:<18}{invoice['client_id']:<14}"
            f"{invoice['amount_kopecks'] / 100:>10.2f}  {invoice['status']:<10}"
            f"{invoice.get('due_date') or '-':<12}{invoice['mcp_id']}"
        )
    reminders = store.list_reminders(5)
    if reminders:
        print("\nпоследние напоминания:")
        for reminder in reminders:
            print(f"  {reminder['sent_at']} {reminder['invoice_id']} ({reminder['kind']})")
    return 0


def cmd_seed(args: argparse.Namespace) -> int:
    """Готовит локальные счета для отладки — без обращения к ЮKassa."""
    store, _ = build_runtime(use_mock=True)
    profile = ensure_client(store, args.client)
    today = date.today()
    plans = [
        ("Онлайн-консультация", 2500, -10, "pending"),
        ("Подписка «Старт»", 399, -3, "pending"),
        ("Обучение, поток 4", 12000, 5, "pending"),
    ]
    for title, rub, day_shift, status in plans[: args.count]:
        due = (today + timedelta(days=day_shift)).isoformat()
        effective = "overdue" if day_shift < 0 and status == "pending" else status
        store.add_invoice(
            client_id=profile["id"],
            kind="payment",
            mcp_id=f"seed-{title[:8]}-{day_shift}",
            amount_kopecks=rub * 100,
            status=effective,
            created_at=(today + timedelta(days=day_shift - 1)).isoformat() + "T10:00:00Z",
            due_date=due,
            description=title,
            pay_url="https://yoomoney.ru/checkout/payments/v2/contract?orderId=seed",
        )
        print(f"  + {title}: {rub} ₽, срок {due} → {effective}")
    return 0


def cmd_overdue(args: argparse.Namespace) -> int:
    """Сценарий Трека 1: найти просрочку, выбрать стратегию, подготовить ссылки."""
    pipeline.configure_logging()
    store, mcp = build_runtime(args.mock)
    profile = ensure_client(store, args.client)
    payload = pipeline.check_overdue(
        store,
        mcp,
        profile,
        apply=args.apply,
        use_llm=args.use_llm,
        notifier=None,
    )
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"проверено: {payload['checked']}, просрочено: {payload['overdue']}")
        for item in payload["actions"]:
            mark = {"remind": "→", "escalate": "!", "skip": "·", "retry_failed": "×"}.get(item["action"], "?")
            print(f"  {mark} {item['payment_id'][:18]:<18} {item['strategy']:<9} {item['action']:<12} {item['reason']}")
            if item.get("new_payment_url"):
                print(f"      ссылка: {item['new_payment_url']}")
        print(f"\n{payload['summary']}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    try:
        import streamlit.web.cli as stcli  # type: ignore
    except ModuleNotFoundError:
        print("Streamlit не установлен: pip install streamlit", file=sys.stderr)
        return 1
    sys.argv = ["streamlit", "run", str(REPO_ROOT / "src" / "web" / "app.py")]
    return stcli.main()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kassa-agent", description="Агент сбора платежей через MCP ЮKassa")
    parser.add_argument("--mock", action="store_true", help="работать с локальной заглушкой вместо ЮKassa")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("smoke", help="создать тестовый платёж 1 ₽ с чеком")
    p.add_argument("--amount", type=float, default=1.0)
    p.add_argument("--client", default=os.environ.get("DEFAULT_PROFILE", "client_A"))
    p.set_defaults(func=cmd_smoke)

    p = sub.add_parser("invoice", help="выставить счёт")
    p.add_argument("--client", default=os.environ.get("DEFAULT_PROFILE", "client_A"))
    p.add_argument("--amount", type=float, required=True)
    p.add_argument("--description", default="Услуга")
    p.add_argument("--due", default=(date.today() + timedelta(days=7)).isoformat())
    p.set_defaults(func=cmd_invoice)

    p = sub.add_parser("sync", help="подтянуть статусы из ЮKassa")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("reminders", help="показать или отправить напоминания")
    p.add_argument("--client", default=os.environ.get("DEFAULT_PROFILE", "client_A"))
    p.add_argument("--send", action="store_true")
    p.add_argument("--no-llm", action="store_true", help="не переписывать текст моделью")
    p.set_defaults(func=cmd_reminders)

    p = sub.add_parser("charge", help="провести автоплатежи по подпискам")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_charge)

    p = sub.add_parser("refund", help="вернуть платёж или его часть")
    p.add_argument("--mcp-id", required=True)
    p.add_argument("--amount", type=float, required=True)
    p.add_argument("--description", default="Возврат")
    p.add_argument("--email", default=None)
    p.set_defaults(func=cmd_refund)

    p = sub.add_parser("status", help="состояние локальной базы")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("seed", help="заполнить базу тестовыми счетами")
    p.add_argument("--client", default=os.environ.get("DEFAULT_PROFILE", "client_A"))
    p.add_argument("--count", type=int, default=3)
    p.set_defaults(func=cmd_seed)

    p = sub.add_parser("overdue", help="Трек 1: проверить просрочки и напомнить")
    p.add_argument("--client", default=os.environ.get("DEFAULT_PROFILE", "client_A"))
    p.add_argument("--apply", action="store_true", help="реально создать ссылки и отправить напоминания")
    p.add_argument("--use-llm", action="store_true", help="переписать текст моделью")
    p.add_argument("--json", action="store_true", help="ответ строго в JSON, как в промпте")
    p.set_defaults(func=cmd_overdue)

    p = sub.add_parser("serve", help="запустить веб-стенд")
    p.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    load_env(REPO_ROOT / ".env")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
