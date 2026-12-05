"""Детерминированная логика агента: чеки, классификация, напоминания.

LLM не участвует в расчётах: суммы, статусы и тексты по умолчанию считает
этот модуль. Модель подключается только как «редактор формулировок»
(``src/agent/llm.py``), поэтому результат воспроизводим и тестируем.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

VAT_WITHOUT = 1  # «без НДС» в справочнике ставок ЮKassa
STATUSES = ("paid", "pending", "overdue", "partial", "refunded", "canceled")


def receipt_item(
    description: str,
    price: str,
    quantity: int | float = 1,
    vat_code: int = VAT_WITHOUT,
    payment_subject: str = "service",
    payment_mode: str = "full_payment",
    measure: str = "piece",
) -> dict[str, Any]:
    """Позиция чека. Цена — строкой с точкой: ``"2500.00"``."""
    return {
        "description": description[:128],
        "amount": {"value": _money(price), "currency": "RUB"},
        "vat_code": vat_code,
        "quantity": quantity,
        "measure": measure,
        "payment_subject": payment_subject,
        "payment_mode": payment_mode,
    }


def build_receipt(
    customer_email: str | None,
    items: list[dict[str, Any]],
    customer_phone: str | None = None,
    tax_system_code: int = 1,
    internet: bool = True,
) -> dict[str, Any]:
    """Полный объект чека: обязательные поля + контакт покупателя."""
    customer: dict[str, Any] = {}
    if customer_email:
        customer["email"] = customer_email
    if customer_phone:
        customer["phone"] = customer_phone
    return {
        "customer": customer,
        "items": items,
        "internet": internet,
        "tax_system_code": tax_system_code,
    }


def receipt_total(receipt: dict[str, Any]) -> str:
    total = 0.0
    for item in receipt.get("items", []):
        total += float(item["amount"]["value"]) * float(item.get("quantity", 1))
    return _money(total)


def classify_payment(
    payment: dict[str, Any],
    due_date: str | date | None = None,
    refunded_kopecks: int = 0,
    today: date | None = None,
) -> str:
    """Сводит платёж и срок оплаты к одному понятному статусу.

    ``paid`` — денег пришло не меньше суммы счёта; ``partial`` — меньше;
    ``overdue`` — срок прошёл, денег нет; ``pending`` — ждём оплату в срок.
    """
    today = today or date.today()
    amount = _kopecks(payment.get("amount", {}).get("value", "0"))
    if payment.get("status") == "canceled":
        return "canceled"
    if payment.get("status") == "succeeded":
        paid = amount - refunded_kopecks
        return "refunded" if paid <= 0 else "paid"
    if due_date is not None:
        due = _as_date(due_date)
        if due < today:
            return "overdue"
    return "pending"


def days_overdue(due_date: str | date, today: date | None = None) -> int:
    today = today or date.today()
    return max(0, (today - _as_date(due_date)).days)


def reminder_text(
    client_name: str,
    amount: str,
    due_date: str | date,
    pay_url: str | None = None,
    today: date | None = None,
    tone: str = "friendly",
) -> str:
    """Шаблон напоминания. LLM может переписать его, сохранив факты."""
    overdue = days_overdue(due_date, today)
    tail = f" Ссылка на оплату: {pay_url}" if pay_url else ""
    if overdue <= 0:
        return (
            f"Здравствуйте, {client_name}! Напоминаем: счёт на {amount} ₽ "
            f"нужно оплатить до {_as_date(due_date):%d.%m.%Y}.{tail}"
        )
    if tone == "strict":
        return (
            f"{client_name}, платёж на {amount} ₽ просрочен на {overdue} дн. "
            f"(срок был {_as_date(due_date):%d.%m.%Y}). "
            f"Просим оплатить в течение 2 рабочих дней.{tail}"
        )
    return (
        f"Здравствуйте, {client_name}! Платёж на {amount} ₽ ожидает оплаты "
        f"уже {overdue} дн. (срок был {_as_date(due_date):%d.%m.%Y}).{tail}"
    )


def next_charge_date(period_start: str | date, period: str) -> date:
    """Дата следующего списания для подписки: ``month`` | ``week`` | ``day``."""
    start = _as_date(period_start)
    if period == "day":
        return date.fromordinal(start.toordinal() + 1)
    if period == "week":
        return date.fromordinal(start.toordinal() + 7)
    if period == "month":
        year = start.year + (start.month // 12)
        month = start.month % 12 + 1
        day = min(start.day, _days_in_month(year, month))
        return date(year, month, day)
    raise ValueError(f"Неизвестный период подписки: {period}")


# --- утилиты -----------------------------------------------------------
def _money(value: str | float) -> str:
    return f"{float(value):.2f}"


def _kopecks(value: str | float) -> int:
    return int(round(float(value) * 100))


def _as_date(value: str | date) -> date:
    if isinstance(value, date):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()


def _days_in_month(year: int, month: int) -> int:
    if month == 12:
        return 31
    nxt = date(year, month + 1, 1)
    return (nxt - date(year, month, 1)).days
