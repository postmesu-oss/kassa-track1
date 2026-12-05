"""Сценарий «проверь просрочки» — один прогон агента.

Возвращает ровно тот JSON, который описан в системном промпте:
``{checked, overdue, actions[], summary}``. Решения принимает код
(``logic.strategy_for``), модель при необходимости только переписывает текст.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..mcp_client.client import MCPError
from . import logic, llm

LOG = logging.getLogger("kassa.pipeline")
PAYMENTS_LIMIT = 100
CREATE_ATTEMPTS = 2  # первая попытка + один повтор по правилу 7
REMINDER_PREFIX = "Просрочка по "  # метка наших же ссылок-напоминаний


def configure_logging(level: int = logging.INFO) -> None:
    """Логи в формате из промпта: `[ts] MCP -> tool(params) -> summary`."""
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
    LOG.handlers = [handler]
    LOG.setLevel(level)
    LOG.propagate = False


def check_overdue(
    store: Any,
    mcp: Any,
    profile: dict[str, Any],
    today: date | None = None,
    apply: bool = False,
    use_llm: bool = False,
    notifier: Any | None = None,
) -> dict[str, Any]:
    """Один прогон проверки просрочки.

    ``apply=False`` — холостой режим: ссылки не создаются, напоминания не
    отправляются, но стратегии и тексты видны.
    """
    today = today or date.today()
    schedule_days = int(profile.get("schedule_days", 3) or 3)
    since = (today - timedelta(days=schedule_days)).isoformat() + "T00:00:00Z"

    payments = _fetch_payments(store, mcp, since, client_id=profile["id"])
    actions: list[dict[str, Any]] = []
    overdue_count = 0

    for payment in payments:
        payment_id = payment["id"]
        fresh = _refresh(mcp, payment_id, payment)
        days, _basis = logic.overdue_by(
            _due_date(store, payment_id), fresh.get("created_at"), today
        )

        if (fresh.get("description") or "").startswith(REMINDER_PREFIX):
            # это ссылка, которую мы сами выпустили в прошлом прогоне, а не долг
            actions.append(
                _action(payment_id, "skip", "pending", "pending",
                        "это наша ссылка-напоминание, повторно не напоминаем")
            )
            continue

        if fresh.get("status") != "pending":
            actions.append(
                _action(payment_id, "skip", "pending", fresh.get("status"),
                        f"статус {fresh.get('status')}: напоминание не нужно")
            )
            continue

        if days > 0:
            overdue_count += 1

        last = _last_reminder(store, payment_id)
        if not logic.reminder_allowed(last):
            actions.append(
                _action(payment_id, "skip", "pending", "pending",
                        f"напоминали {last}: чаще одного раза в 24 ч нельзя")
            )
            continue

        decision = logic.strategy_for(
            fresh,
            profile,
            due_date=_due_date(store, payment_id),
            prior_overdue=_prior_overdue(store, payment_id),
            refund_requested=bool((fresh.get("description") or "").lower().find("refund") >= 0),
            today=today,
        )
        LOG.info("LLM -> decision: %s, %s", decision["strategy"], decision["reason"])

        if decision["strategy"] == "escalate":
            LOG.info("ACTION -> escalate, %s", payment_id)
            actions.append(
                _action(
                    payment_id, "escalate", "escalate", "pending", decision["reason"],
                    recommended_next_step="позвонить клиенту и подтвердить намерение оплатить",
                )
            )
            continue

        url, text, status = _remind(
            store, mcp, profile, fresh, decision, apply=apply, use_llm=use_llm, notifier=notifier
        )
        action = "remind" if status in {"planned", "created", "sent"} else status
        LOG.info("ACTION -> %s, %s", action, payment_id)
        actions.append(
            _action(
                payment_id, action, decision["strategy"], "pending", decision["reason"],
                new_payment_url=url, message_text=text,
            )
        )

    result = {
        "checked": len(payments),
        "overdue": overdue_count,
        "actions": actions,
        "summary": summarize(actions, len(payments), overdue_count, apply=apply),
    }
    store.log("overdue_run", {"checked": len(payments), "actions": len(actions), "apply": apply})
    return result


# --- шаги --------------------------------------------------------------
def _fetch_payments(store: Any, mcp: Any, since: str, client_id: str | None = None) -> list[dict[str, Any]]:
    """Платежи из ЮKassa; при недоступности — локальные «pending»."""
    try:
        response = mcp.get_payments(status="pending", created_at_gte=since, limit=PAYMENTS_LIMIT)
        items = response.get("items", [])
        LOG.info("MCP -> get_payments(status=pending, created_at_gte=%s) -> %s шт.", since, len(items))
        # в магазине могут быть платежи, которые ведёт другой профиль/система:
        # работаем только с тем, что уже заведено у этого клиента
        mine = {inv["mcp_id"] for inv in store.list_invoices(client_id=client_id)} if client_id else set()
        foreign = [item["id"] for item in items if mine and item["id"] not in mine]
        if foreign:
            LOG.info("MCP -> пропускаю %s чужих платежей (не в базе клиента %s)",
                     len(foreign), client_id)
            items = [item for item in items if item["id"] in mine]
        if items:
            return items
        LOG.info("MCP -> список пуст, беру локальные счета (демо-режим)")
        return _local_pending(store, client_id)
    except MCPError as exc:
        LOG.warning("MCP -> get_payments -> ошибка: %s; беру локальные счета", exc)
        return _local_pending(store, client_id)


def _local_pending(store: Any, client_id: str | None = None) -> list[dict[str, Any]]:
    """Локальные «pending» счета — для демо на seed-данных и офлайна."""
    result: list[dict[str, Any]] = []
    for status in ("pending", "overdue"):
        for invoice in store.list_invoices(client_id=client_id, status=status):
            result.append(
                {
                    "id": invoice["mcp_id"],
                    # локальный «overdue» — наш производный статус, в ЮKassa он pending
                    "status": "pending",
                    "amount": {"value": f"{invoice['amount_kopecks'] / 100:.2f}", "currency": "RUB"},
                    "created_at": invoice["created_at"],
                    "description": invoice.get("description") or "",
                }
            )
    return result


def _refresh(mcp: Any, payment_id: str, fallback: dict[str, Any]) -> dict[str, Any]:
    try:
        fresh = mcp.get_payment(payment_id)
        LOG.info("MCP -> get_payment(id=%s) -> %s", payment_id, fresh.get("status"))
        return fresh
    except MCPError as exc:
        LOG.warning("MCP -> get_payment(id=%s) -> ошибка: %s", payment_id, exc)
        return fallback


def _remind(
    store: Any,
    mcp: Any,
    profile: dict[str, Any],
    payment: dict[str, Any],
    decision: dict[str, Any],
    apply: bool,
    use_llm: bool,
    notifier: Any | None,
) -> tuple[str | None, str | None, str]:
    amount_value = f"{float(payment['amount']['value']):.2f}"
    description = f"{REMINDER_PREFIX}{payment['id']}"
    text = logic.reminder_body(payment["id"], amount_value, decision["overdue_days"], None, profile)

    if not apply:
        return None, text, "planned"

    receipt = logic.build_receipt(
        customer_email=profile.get("contact_email"),
        items=[logic.receipt_item(description, amount_value)],
        tax_system_code=int(profile.get("tax_system_code", 1)),
    )
    try:
        link = _create_link(mcp, {"value": amount_value, "currency": "RUB"}, description, receipt)
    except MCPError as exc:
        LOG.warning("ACTION -> retry_failed, %s (%s)", payment["id"], exc)
        return None, None, "retry_failed"

    url = link.get("confirmation_url")
    store.add_invoice(
        client_id=profile["id"],
        kind="payment",
        mcp_id=link["id"],
        amount_kopecks=int(round(float(amount_value) * 100)),
        status=link.get("status", "pending"),
        created_at=link.get("created_at") or datetime.now(timezone.utc).isoformat(),
        description=description,
        pay_url=url,
        receipt=receipt,
    )
    text = logic.reminder_body(payment["id"], amount_value, decision["overdue_days"], url, profile)
    if use_llm:
        text = llm.rewrite_reminder(text, tone=str(profile.get("tone", "friendly")))
    if notifier is not None:
        result = notifier.send(text, to=profile.get("contact_email"))
        LOG.info("ACTION -> notify via %s -> %s", result.channel, "ok" if result.ok else result.detail)
        if not result.ok:
            return url, text, "retry_failed"
    store.add_reminder(
        _invoice_id(store, payment["id"]), "overdue", "auto", text,
        datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    )
    return url, text, "sent" if notifier is not None else "created"


def _create_link(mcp: Any, amount: dict[str, str], description: str, receipt: dict[str, Any]) -> dict[str, Any]:
    """create_payment с одним повтором на таймауте (правило 7)."""
    last_error: MCPError | None = None
    for attempt in range(1, CREATE_ATTEMPTS + 1):
        try:
            link = mcp.create_payment(
                amount=amount, description=description, receipt=receipt
            )
            LOG.info("MCP -> create_payment(%s, попытка %s) -> %s", amount["value"], attempt, link["id"])
            return link
        except MCPError as exc:
            last_error = exc
            LOG.warning("MCP -> create_payment(%s, попытка %s) -> ошибка: %s", amount["value"], attempt, exc)
            if "таймаут" not in str(exc).lower() and "timeout" not in str(exc).lower():
                raise
    raise last_error or MCPError("create_payment не удался")


def _action(
    payment_id: str,
    action: str,
    strategy: str,
    status: str,
    reason: str,
    new_payment_url: str | None = None,
    message_text: str | None = None,
    recommended_next_step: str | None = None,
) -> dict[str, Any]:
    item = {
        "payment_id": payment_id,
        "strategy": strategy,
        "action": action,
        "reason": reason,
        "new_payment_url": new_payment_url,
        "message_text": message_text,
    }
    if recommended_next_step:
        item["recommended_next_step"] = recommended_next_step
    return item


def summarize(actions: list[dict[str, Any]], checked: int, overdue: int, apply: bool = False) -> str:
    """Детерминированная сводка владельцу — без модели и без домыслов."""
    reminds = [a for a in actions if a["action"] in {"remind", "created", "sent"}]
    escalated = [a for a in actions if a["action"] == "escalate"]
    skipped = [a for a in actions if a["action"] == "skip"]
    failed = [a for a in actions if a["action"] == "retry_failed"]
    parts = [
        f"Проверено платежей: {checked}, просрочено: {overdue}.",
        f"Напоминаний {'подготовлено' if not apply else 'сформировано'}: {len(reminds)}.",
        f"Эскалировано: {len(escalated)}." if escalated else "Эскалаций нет.",
        f"Пропущено: {len(skipped)}." if skipped else "",
        f"Не удалось создать ссылку: {len(failed)}." if failed else "",
        "Требуется решение владельца по эскалациям." if escalated else "",
    ]
    return " ".join(part for part in parts if part)


def _due_date(store: Any, payment_id: str) -> str | None:
    invoice = store.get_invoice_by_mcp_id(payment_id)
    return invoice.get("due_date") if invoice else None


def _invoice_id(store: Any, payment_id: str) -> str:
    invoice = store.get_invoice_by_mcp_id(payment_id)
    return invoice["id"] if invoice else payment_id


def _prior_overdue(store: Any, payment_id: str) -> bool:
    invoice = store.get_invoice_by_mcp_id(payment_id)
    if not invoice:
        return False
    return any(
        reminder["kind"] == "overdue"
        for reminder in store.list_reminders(50)
        if reminder["invoice_id"] == invoice["id"]
    )


def _last_reminder(store: Any, payment_id: str) -> str | None:
    return store.last_reminder_at(_invoice_id(store, payment_id))
