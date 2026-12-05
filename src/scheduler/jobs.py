"""Периодические задачи агента: сверка статусов, напоминания, автоплатежи.

Расписание живёт на нашей стороне: MCP-сервер ЮKassa выполняет ровно один
вызов за раз и никаких периодов не помнит.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..agent import logic, llm
from ..mcp_client.client import MCPError


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sync_statuses(store: Any, mcp: Any, today: date | None = None) -> list[dict[str, Any]]:
    """Подтягивает статусы из ЮKassa и пересчитывает локальный статус."""
    today = today or date.today()
    changed: list[dict[str, Any]] = []
    for invoice in store.list_invoices():
        if invoice["status"] in {"paid", "refunded", "canceled"}:
            continue
        try:
            if invoice["kind"] == "invoice":
                remote = mcp.get_invoice(invoice["mcp_id"])
            else:
                remote = mcp.get_payment(invoice["mcp_id"])
        except MCPError:
            continue
        status = logic.classify_payment(
            remote, invoice.get("due_date"), store.refunded_kopecks(invoice["id"]), today
        )
        if status != invoice["status"]:
            store.set_invoice_status(
                invoice["id"], status, _now() if status in {"paid", "refunded"} else None
            )
            store.log("status_changed", {"invoice": invoice["id"], "to": status})
            changed.append({"invoice": invoice["id"], "from": invoice["status"], "to": status})
    return changed


def build_reminder_queue(
    store: Any,
    today: date | None = None,
    interval_days: int = 3,
    upcoming_days: int = 3,
    tone: str = "friendly",
) -> list[dict[str, Any]]:
    """Кому и что напомнить: просроченные и те, где срок подходит."""
    today = today or date.today()
    queue: list[dict[str, Any]] = []
    for invoice in store.list_invoices():
        if invoice["status"] not in {"overdue", "pending"}:
            continue
        due = invoice.get("due_date")
        if due:
            due_date = logic._as_date(due)  # noqa: SLF001 — внутренний хелпер
            if invoice["status"] == "pending" and (due_date - today).days > upcoming_days:
                continue
        else:
            continue
        last = store.last_reminder_at(invoice["id"])
        if last:
            last_date = logic._as_date(last)
            if (today - last_date).days < interval_days:
                continue
        client = store.get_client(invoice["client_id"]) or {"name": invoice["client_id"],
                                                            "contact_email": None}
        text = logic.reminder_text(
            client_name=client.get("name") or invoice["client_id"],
            amount=f"{invoice['amount_kopecks'] / 100:.2f}",
            due_date=due,
            pay_url=invoice.get("pay_url"),
            today=today,
            tone=tone,
        )
        queue.append(
            {
                "invoice_id": invoice["id"],
                "client_id": invoice["client_id"],
                "email": client.get("contact_email"),
                "kind": "overdue" if invoice["status"] == "overdue" else "upcoming",
                "text": text,
            }
        )
    return queue


def send_reminders(
    store: Any,
    queue: list[dict[str, Any]],
    notifiers: list[Any],
    today: date | None = None,
    use_llm: bool = True,
    tone: str = "friendly",
) -> list[dict[str, Any]]:
    """Отправляет очередь напоминаний и фиксирует факт отправки."""
    today = today or date.today()
    results: list[dict[str, Any]] = []
    for item in queue:
        text = llm.rewrite_reminder(item["text"], tone=tone) if use_llm else item["text"]
        sent_any = False
        for notifier in notifiers:
            to = item.get("email") if notifier.channel == "email" else None
            result = notifier.send(text, to=to)
            sent_any = sent_any or result.ok
            results.append(
                {
                    "invoice_id": item["invoice_id"],
                    "channel": result.channel,
                    "ok": result.ok,
                    "detail": result.detail,
                }
            )
        if sent_any:
            store.add_reminder(item["invoice_id"], item["kind"], "auto", text, _now())
    return results


def charge_due_subscriptions(
    store: Any, mcp: Any, today: date | None = None, dry_run: bool = False
) -> list[dict[str, Any]]:
    """Повторные списания по сохранённому способу оплаты."""
    today = today or date.today()
    results: list[dict[str, Any]] = []
    for sub in store.due_subscriptions(today):
        client = store.get_client(sub["client_id"]) or {}
        amount = {"value": f"{sub['amount_kopecks'] / 100:.2f}", "currency": "RUB"}
        receipt = logic.build_receipt(
            customer_email=client.get("contact_email") or "buyer@example.com",
            items=[logic.receipt_item(sub["description"], amount["value"])],
        )
        if dry_run:
            results.append({"subscription": sub["id"], "status": "dry-run", "amount": amount["value"]})
            continue
        try:
            payment = mcp.create_payment(
                amount=amount,
                description=sub["description"],
                receipt=receipt,
                payment_method_id=sub["payment_method_id"],
            )
        except MCPError as exc:
            store.log("charge_failed", {"subscription": sub["id"], "error": str(exc)})
            results.append({"subscription": sub["id"], "status": "error", "error": str(exc)})
            continue
        store.add_invoice(
            client_id=sub["client_id"],
            kind="payment",
            mcp_id=payment["id"],
            amount_kopecks=sub["amount_kopecks"],
            status="paid" if payment.get("status") == "succeeded" else "pending",
            created_at=payment.get("created_at") or _now(),
            description=sub["description"],
            pay_url=payment.get("confirmation_url"),
            receipt=receipt,
        )
        store.shift_subscription(
            sub["id"], logic.next_charge_date(sub["next_charge_at"], sub["period"]).isoformat()
        )
        results.append({"subscription": sub["id"], "status": payment.get("status"), "payment_id": payment["id"]})
    return results


def run_once(
    store: Any,
    mcp: Any,
    notifiers: list[Any],
    today: date | None = None,
    interval_days: int = 3,
    tone: str = "friendly",
    use_llm: bool = True,
) -> dict[str, Any]:
    """Один прогон: сверка → напоминания → списания."""
    today = today or date.today()
    changed = sync_statuses(store, mcp, today)
    queue = build_reminder_queue(store, today, interval_days=interval_days, tone=tone)
    sent = send_reminders(store, queue, notifiers, today, use_llm=use_llm, tone=tone)
    charged = charge_due_subscriptions(store, mcp, today)
    return {"statuses": changed, "reminders": sent, "charges": charged}
