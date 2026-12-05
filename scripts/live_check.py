#!/usr/bin/env python3
"""Проверка на живом стенде ЮKassa: то, что не проверить на заглушке.

    python scripts/live_check.py
    python scripts/live_check.py --refund-payment-id <id> --refund-amount 1.00

Читает YOOKASSA_MCP_URL и MCP_YOOKASSA_API_KEY из окружения или .env.
Создаёт реальные тестовые операции в тестовом магазине (1 ₽), сам ничего не
оплачивает. Возврат делается только по явно указанному успешному платежу.
Код 1 — если хотя бы одна проверка упала.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agent import logic  # noqa: E402
from src.main import load_env  # noqa: E402
from src.mcp_client.client import MCPError, YooKassaMCP  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"{'✓' if ok else '✗'} {name}" + (f" — {detail}" if detail else ""))


def wait_for(fn: Callable[[], Any], attempts: int = 6, delay: float = 2.0) -> Any:
    """Стенд обновляет списки с задержкой: повторяем чтение, а не верим первому."""
    result = None
    for _ in range(attempts):
        result = fn()
        if result:
            return result
        time.sleep(delay)
    return result


def receipt(value: str = "1.00", description: str = "Проверка стенда") -> dict:
    return logic.build_receipt(
        customer_email="buyer@example.com",
        items=[logic.receipt_item(description, value)],
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refund-payment-id", default=None,
                        help="id успешного платежа, по которому проверить возврат")
    parser.add_argument("--refund-amount", default=None, help="сумма возврата, например 1.00")
    args = parser.parse_args(argv)

    load_env(Path(__file__).resolve().parent.parent / ".env")
    mcp = YooKassaMCP()

    # 1. связь и состав инструментов
    try:
        tools = mcp.list_tools()
        names = sorted(t["name"] for t in tools)
        check("связь с MCP-сервером", True, mcp.url)
        check("обнаружено 9 инструментов", len(names) == 9, ", ".join(names))
    except Exception as exc:  # noqa: BLE001
        check("связь с MCP-сервером", False, str(exc))
        return 1

    # 2. платёж с чеком
    payment = mcp.create_payment(
        amount={"value": "1.00", "currency": "RUB"},
        description="Проверка стенда: платёж с чеком",
        receipt=receipt(),
    )
    check("create_payment → pending + ссылка",
          payment.get("status") == "pending" and bool(payment.get("confirmation_url")),
          payment.get("id", ""))
    payment_id = payment["id"]

    # 3. чтение статуса
    fresh = mcp.get_payment(payment_id)
    check("get_payment → тот же платёж", fresh.get("id") == payment_id, fresh.get("status", ""))

    # 4. чек до оплаты не появляется
    receipts = mcp.get_receipts(payment_id=payment_id)
    check("get_receipts по pending → пусто", receipts.get("items") == [], "ожидаемое поведение")

    # 5. счёт: обязательны cart и expires_at
    invoice = mcp.create_invoice(
        amount={"value": "1.00", "currency": "RUB"},
        cart=[{"description": "Проверка стенда", "price": {"value": "1.00", "currency": "RUB"},
               "quantity": 1}],
        expires_at="2026-12-31T23:59:59Z",
        description="Проверка стенда: счёт",
        receipt=receipt(),
    )
    check("create_invoice → pending + url",
          invoice.get("status") == "pending" and bool(invoice.get("url")), invoice.get("id", ""))
    check("get_invoice → тот же счёт", mcp.get_invoice(invoice["id"]).get("id") == invoice["id"])

    # 6. чек обязателен при включённом режиме проверки чеков
    try:
        mcp.create_payment(amount={"value": "1.00", "currency": "RUB"},
                           description="Проверка стенда: без чека")
        check("create_payment без чека отклоняется", False, "сервер принял платёж без чека")
    except MCPError as exc:
        check("create_payment без чека отклоняется", True, str(exc).splitlines()[0][:80])

    # 7. возврат по неоплаченному платежу невозможен
    try:
        mcp.create_refund(payment_id=payment_id, amount={"value": "1.00", "currency": "RUB"},
                          receipt=receipt())
        check("возврат по pending отклоняется", False, "сервер принял возврат")
    except MCPError as exc:
        check("возврат по pending отклоняется", True, str(exc).splitlines()[-1][:80])

    # 8. список платежей: стенд обновляет его с задержкой
    found = wait_for(lambda: payment_id in
                     [i["id"] for i in mcp.get_payments(limit=100).get("items", [])])
    check("get_payments видит созданный платёж", bool(found), "с учётом задержки выдачи")

    # 9. возврат по успешному платежу (только по явному запросу)
    if args.refund_payment_id and args.refund_amount:
        pid, amount = args.refund_payment_id, args.refund_amount
        try:
            refund = mcp.create_refund(
                payment_id=pid,
                amount={"value": amount, "currency": "RUB"},
                description="Проверка стенда: возврат",
                receipt=receipt(amount, "Возврат: проверка стенда"),
            )
        except MCPError as exc:
            check("create_refund по успешному платежу", False, str(exc).splitlines()[-1][:120])
        else:
            check("create_refund по успешному платежу",
                  refund.get("status") == "succeeded", refund.get("id", ""))
            check("get_refund → тот же возврат",
                  mcp.get_refund(refund["id"]).get("id") == refund["id"])
            listed = wait_for(
                lambda: [r for r in mcp.get_refunds(payment_id=pid).get("items", [])
                         if r["id"] == refund["id"]]
            )
            check("get_refunds по payment_id видит возврат", bool(listed),
                  "с учётом задержки выдачи")
            refund_receipts = wait_for(
                lambda: mcp.get_receipts(refund_id=refund["id"]).get("items") or []
            )
            check("get_receipts по возврату → чек возврата", bool(refund_receipts),
                  refund_receipts[0]["type"] if refund_receipts else "нет чека")

    failed = [name for name, ok, _ in RESULTS if not ok]
    print()
    print(f"итог: {len(RESULTS) - len(failed)}/{len(RESULTS)} проверок пройдено")
    if failed:
        print("провалено: " + "; ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
