"""Тесты логики: чек, классификация, напоминания, планировщик."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

from src.agent import logic
from src.db.store import Store
from src.mcp_client.client import MockYooKassa
from src.notifiers.base import ConsoleNotifier
from src.scheduler import jobs

TODAY = date(2026, 12, 5)


class ReceiptTests(unittest.TestCase):
    def test_receipt_item_money_format(self) -> None:
        item = logic.receipt_item("Услуга", 2500)
        self.assertEqual(item["amount"]["value"], "2500.00")
        self.assertEqual(item["measure"], "piece")
        self.assertEqual(item["vat_code"], 1)

    def test_receipt_total_sums_items(self) -> None:
        receipt = logic.build_receipt(
            "buyer@example.com",
            [
                logic.receipt_item("Консультация", "2500.00"),
                logic.receipt_item("Материалы", "500.00", quantity=2),
            ],
        )
        self.assertEqual(logic.receipt_total(receipt), "3500.00")

    def test_receipt_requires_contact(self) -> None:
        receipt = logic.build_receipt(None, [logic.receipt_item("Услуга", "10.00")])
        from src.mcp_client.client import validate_receipt

        errors = validate_receipt(receipt)
        self.assertTrue(any("email" in e or "phone" in e for e in errors))


class ClassificationTests(unittest.TestCase):
    def test_succeeded_is_paid(self) -> None:
        payment = {"status": "succeeded", "amount": {"value": "100.00"}}
        self.assertEqual(logic.classify_payment(payment, "2026-01-01", today=TODAY), "paid")

    def test_fully_refunded(self) -> None:
        payment = {"status": "succeeded", "amount": {"value": "100.00"}}
        self.assertEqual(
            logic.classify_payment(payment, None, refunded_kopecks=10000, today=TODAY), "refunded"
        )

    def test_overdue(self) -> None:
        payment = {"status": "pending", "amount": {"value": "100.00"}}
        self.assertEqual(logic.classify_payment(payment, "2026-12-01", today=TODAY), "overdue")
        self.assertEqual(logic.days_overdue("2026-12-01", today=TODAY), 4)

    def test_pending_in_future(self) -> None:
        payment = {"status": "pending", "amount": {"value": "100.00"}}
        self.assertEqual(logic.classify_payment(payment, "2026-12-20", today=TODAY), "pending")

    def test_canceled(self) -> None:
        self.assertEqual(
            logic.classify_payment({"status": "canceled", "amount": {"value": "1.00"}}, None, today=TODAY),
            "canceled",
        )


class ReminderTests(unittest.TestCase):
    def test_friendly_reminder_has_facts(self) -> None:
        text = logic.reminder_text("ООО «Ромашка»", "2500.00", "2026-12-01", "https://pay", today=TODAY)
        self.assertIn("2500.00", text)
        self.assertIn("4 дн", text)
        self.assertIn("https://pay", text)

    def test_strict_tone(self) -> None:
        text = logic.reminder_text(
            "ИП Соколов", "399.00", "2026-12-01", None, today=TODAY, tone="strict"
        )
        self.assertIn("2 рабочих дней", text)

    def test_next_charge_month_handles_short_month(self) -> None:
        self.assertEqual(logic.next_charge_date("2026-01-31", "month"), date(2026, 2, 28))
        self.assertEqual(logic.next_charge_date("2026-12-15", "week"), date(2026, 12, 22))


class SchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.tmp.name, "test.db"))
        self.store.add_client("client_A", "ООО «Ромашка»", "client_A", email="buyer@example.com")
        self.mcp = MockYooKassa()

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def _invoice(self, due: str, status: str = "pending", mcp_id: str | None = None) -> dict:
        return self.store.add_invoice(
            client_id="client_A",
            kind="payment",
            mcp_id=mcp_id or f"seed-{due}",
            amount_kopecks=250000,
            status=status,
            created_at="2026-12-01T10:00:00Z",
            due_date=due,
            description="Консультация",
            pay_url="https://pay/1",
        )

    def test_queue_contains_overdue_only(self) -> None:
        self._invoice("2026-12-01", "overdue")
        self._invoice("2026-12-20", "pending")
        queue = jobs.build_reminder_queue(self.store, today=TODAY)
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["kind"], "overdue")

    def test_upcoming_reminder_within_window(self) -> None:
        self._invoice("2026-12-07", "pending")
        queue = jobs.build_reminder_queue(self.store, today=TODAY, upcoming_days=3)
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["kind"], "upcoming")

    def test_reminder_interval_is_respected(self) -> None:
        invoice = self._invoice("2026-12-01", "overdue")
        jobs.send_reminders(
            self.store,
            jobs.build_reminder_queue(self.store, today=TODAY),
            [ConsoleNotifier()],
            today=TODAY,
            use_llm=False,
        )
        self.assertEqual(len(jobs.build_reminder_queue(self.store, today=TODAY, interval_days=3)), 0)
        self.assertEqual(len(self.store.list_reminders()), 1)
        self.assertTrue(invoice)

    def test_sync_updates_status_from_remote(self) -> None:
        payment = self.mcp.create_payment(
            amount={"value": "2500.00", "currency": "RUB"},
            receipt=logic.build_receipt("buyer@example.com", [logic.receipt_item("Консультация", "2500.00")]),
        )
        self._invoice("2026-12-20", "pending", mcp_id=payment["id"])
        self.mcp.pay(payment["id"])
        changed = jobs.sync_statuses(self.store, self.mcp, today=TODAY)
        self.assertEqual(changed[0]["to"], "paid")

    def test_subscription_charge_moves_next_date(self) -> None:
        sub = self.store.add_subscription(
            client_id="client_A",
            amount_kopecks=39900,
            description="Подписка «Старт»",
            period="month",
            next_charge_at="2026-12-01",
            payment_method_id="pm-123",
            created_at="2026-11-01T00:00:00Z",
        )
        # сохраняем способ оплаты первым платежом, иначе заглушка отвергнет pm-123
        first = self.mcp.create_payment(
            amount={"value": "399.00", "currency": "RUB"},
            receipt=logic.receipt_item("Подписка", "399.00") and logic.build_receipt(
                "buyer@example.com", [logic.receipt_item("Подписка", "399.00")]
            ),
            save_payment_method="required",
        )
        self.mcp.pay(first["id"], method_id="pm-123")
        results = jobs.charge_due_subscriptions(self.store, self.mcp, today=TODAY)
        self.assertEqual(results[0]["status"], "succeeded")
        sub_row = self.store.conn.execute("SELECT * FROM subscriptions WHERE id=?", (sub,)).fetchone()
        self.assertEqual(sub_row["next_charge_at"], "2027-01-01")


if __name__ == "__main__":
    unittest.main()
