"""Детерминированная логика агента: чеки, классификация, напоминания.

LLM не участвует в расчётах: суммы, статусы и тексты по умолчанию считает
этот модуль. Модель подключается только как «редактор формулировок»
(``src/agent/llm.py``), поэтому результат воспроизводим и тестируем.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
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
def _human_money(value: str | float) -> str:
    """45000.00 → «45 000», 2500.50 → «2 500,50»."""
    number = float(value)
    if abs(number - round(number)) < 0.005:
        return f"{int(round(number)):,}".replace(",", " ")
    return f"{number:,.2f}".replace(",", " ").replace(".", ",")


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


# --- стратегии напоминаний (Трек 1: просрочки) -------------------------
SOFT_MAX_DAYS = 3
FIRM_MAX_DAYS = 7
REMINDER_MIN_HOURS = 24


def overdue_by(
    due_date: str | date | None,
    created_at: str | None,
    today: date | None = None,
) -> tuple[int, str]:
    """Дней просрочки и на что опирались.

    Срок оплаты — правильная база. ``created_at`` используется только как
    запасной вариант, и это явно возвращается наружу.
    """
    today = today or date.today()
    if due_date:
        return max(0, (today - _as_date(due_date)).days), "due_date"
    if created_at:
        return max(0, (today - _as_date(created_at)).days), "created_at"
    return 0, "unknown"


def strategy_for(
    payment: dict[str, Any],
    profile: dict[str, Any],
    due_date: str | date | None = None,
    prior_overdue: bool = False,
    refund_requested: bool = False,
    today: date | None = None,
) -> dict[str, Any]:
    """Классификация: soft / firm / escalate, с числами в обосновании."""
    amount = float(payment.get("amount", {}).get("value", "0") or 0)
    threshold = float(profile.get("threshold_amount", 0) or 0)
    days, basis = overdue_by(due_date, payment.get("created_at"), today)
    amount_text = f"{amount:,.0f}".replace(",", " ")

    if refund_requested:
        strategy, reason = "escalate", "по платежу запрошен возврат"
    elif threshold and amount >= threshold:
        strategy = "escalate"
        reason = f"сумма {amount_text} ₽ не ниже порога {threshold:,.0f} ₽".replace(",", " ")
    elif days > FIRM_MAX_DAYS:
        strategy, reason = "escalate", f"просрочка {days} дн. больше {FIRM_MAX_DAYS}"
    elif prior_overdue:
        strategy, reason = "escalate", "повторная просрочка по этому платежу"
    elif days > SOFT_MAX_DAYS:
        strategy, reason = "firm", f"просрочка {days} дн. (4–7), сумма ниже порога"
    else:
        strategy, reason = "soft", f"просрочка {max(days, 0)} дн. (1–3), сумма ниже порога"

    if basis == "created_at":
        reason += "; срок оплаты неизвестен, считали от даты создания"
    return {
        "payment_id": payment.get("id"),
        "overdue_days": days,
        "strategy": strategy,
        "reason": reason,
    }


def reminder_allowed(last_reminder_at: str | None, now: datetime | None = None,
                     min_hours: int = REMINDER_MIN_HOURS) -> bool:
    """Не чаще одного напоминания в 24 часа по одному платежу."""
    if not last_reminder_at:
        return True
    now = now or datetime.now(timezone.utc)
    last = _as_datetime(last_reminder_at)
    return (now - last).total_seconds() >= min_hours * 3600


def reminder_body(
    payment_id: str,
    amount: str,
    overdue_days: int,
    url: str | None,
    profile: dict[str, Any],
) -> str:
    """Резервный текст напоминания, если LLM недоступна."""
    brand = profile.get("brand_name") or profile.get("name") or "Компания"
    tone = str(profile.get("tone", "friendly"))
    tail = f"\nОплатить: {url}" if url else ""
    amount = _human_money(amount)
    if overdue_days > 0:
        overdue_phrase = f"просрочен на {overdue_days} дн."
        overdue_soft = f"ждёт оплаты уже {overdue_days} дн"
    else:
        overdue_phrase = "ожидает оплаты"
        overdue_soft = "ждёт оплаты"
    if tone == "formal":
        return (
            f"Уведомляем: платёж {payment_id} на {amount} ₽ {overdue_phrase}. "
            f"Просим произвести оплату в ближайшее время.{tail}"
        )
    if tone == "neutral":
        return f"Платёж {payment_id} на {amount} ₽ {overdue_phrase}.{tail}"
    return (
        f"Здравствуйте! Небольшое напоминание от «{brand}»: платёж на {amount} ₽ "
        f"{overdue_soft}. Будем рады, если получится закрыть его сегодня.{tail}"
    )


def _as_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
