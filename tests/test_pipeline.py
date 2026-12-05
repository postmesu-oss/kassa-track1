"""Тесты сценария «проверь просрочки» (Трек 1)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date

from src.agent import logic, pipeline
from src.db.store import Store
from src.mcp_client.client import MockYooKassa

TODAY = date(2026, 12, 5)
PROFILE = {
    "id": "client_A",
    "name": "ООО «Ромашка»",
    "brand_name": "Ромашка",
    "tone": "friendly",
    "threshold_amount": 50000,
    "overdue_days": 1,
    "schedule_days": 3,
    "tax_system_code": 1,
    "contact_email": "buyer@example.com",
}


class OverduePipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.tmp.name, "test.db"))
        self.store.add_client("client_A", PROFILE["name"], "client_A", email=PROFILE["contact_email"])
        self.mcp = MockYooKassa()

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def _payment(self, rub: int, due: str, status_paid: bool = False) -> dict:
        """Платёж в ЮKassa + запись в локальной БД со сроком."""
        payment = self.mcp.create_payment(
            amount={"value": f"{rub:.2f}", "currency": "RUB"},
            description=f"Услуга на {rub}",
            receipt=logic.build_receipt(
                PROFILE["contact_email"], [logic.receipt_item("Услуга", f"{rub:.2f}")]
            ),
        )
        self.store.add_invoice(
            client_id="client_A",
            kind="payment",
            mcp_id=payment["id"],
            amount_kopecks=rub * 100,
            status="pending",
            created_at="2026-11-20T10:00:00Z",
            due_date=due,
            description=f"Услуга на {rub}",
        )
        if status_paid:
            self.mcp.pay(payment["id"])
            invoice = self.store.get_invoice_by_mcp_id(payment["id"])
            self.store.set_invoice_status(invoice["id"], "paid")
        return payment

    def test_small_overdue_gets_soft_reminder(self) -> None:
        self._payment(2500, "2026-12-03")  # 2 дня просрочки
        result = pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY)
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["overdue"], 1)
        self.assertEqual(result["actions"][0]["strategy"], "soft")
        self.assertEqual(result["actions"][0]["action"], "remind")
        self.assertIsNone(result["actions"][0]["new_payment_url"])  # dry-run
        self.assertIn("2 дн", result["actions"][0]["message_text"])

    def test_medium_overdue_gets_firm(self) -> None:
        self._payment(2500, "2026-12-01")  # 4 дня
        result = pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY)
        self.assertEqual(result["actions"][0]["strategy"], "firm")

    def test_large_amount_escalates_without_new_payment(self) -> None:
        self._payment(80000, "2026-12-01")
        before = len(self.mcp.payments)
        result = pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY, apply=True)
        action = result["actions"][0]
        self.assertEqual(action["strategy"], "escalate")
        self.assertEqual(action["action"], "escalate")
        self.assertIn("порог", action["reason"])
        self.assertEqual(len(self.mcp.payments), before)  # ни одной новой ссылки
        self.assertFalse([c for c in self.mcp.calls if c[0] == "create_payment"])

    def test_long_overdue_escalates(self) -> None:
        self._payment(100, "2026-11-20")  # 15 дней
        result = pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY)
        self.assertEqual(result["actions"][0]["strategy"], "escalate")
        self.assertIn("больше 7", result["actions"][0]["reason"])

    def test_apply_creates_link_and_records_reminder(self) -> None:
        self._payment(2500, "2026-12-03")
        result = pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY, apply=True)
        action = result["actions"][0]
        self.assertEqual(action["action"], "remind")
        self.assertTrue(action["new_payment_url"].startswith("https://"))
        new_invoice = self.store.get_invoice_by_mcp_id(
            self.mcp.get_payments(limit=100)["items"][-1]["id"]
        )
        self.assertIn("Просрочка по", new_invoice["description"])
        self.assertEqual(len(self.store.list_reminders()), 1)

    def test_second_run_same_day_is_skipped(self) -> None:
        self._payment(2500, "2026-12-03")
        pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY, apply=True)
        again = pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY, apply=True)
        self.assertEqual(again["actions"][0]["action"], "skip")
        self.assertIn("24", again["actions"][0]["reason"])

    def test_own_reminder_link_is_not_reminded_again(self) -> None:
        self._payment(2500, "2026-12-03")
        pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY, apply=True)
        again = pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY, apply=True)
        links = [a for a in again["actions"] if "ссылку-напоминание" in a["reason"] or "напоминание" in a["reason"]]
        self.assertTrue(links)
        # новую ссылку на нашей же ссылке не создаём
        self.assertTrue(all(a["new_payment_url"] is None for a in again["actions"]))

    def test_paid_payment_is_not_in_pending_list(self) -> None:
        """Оплаченный платёж не попадает в выборку pending — и это правильно."""
        self._payment(2500, "2026-12-03", status_paid=True)
        result = pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY)
        self.assertEqual(result["checked"], 0)
        self.assertEqual(result["actions"], [])

    def test_race_when_list_says_pending_but_payment_succeeded(self) -> None:
        """Список отстал, а get_payment уже показал succeeded — напоминания нет."""
        payment = self._payment(2500, "2026-12-03")
        stale = dict(payment, status="pending")
        self.mcp.pay(payment["id"])

        class StaleListMCP:
            """Отдаёт устаревший список, но честный get_payment."""

            def __init__(self, mcp, item):
                self.mcp = mcp
                self.item = item

            def get_payments(self, **kwargs):
                return {"items": [self.item]}

            def get_payment(self, id):
                return self.mcp.get_payment(id)

        stale_mcp = StaleListMCP(self.mcp, stale)
        result = pipeline.check_overdue(self.store, stale_mcp, PROFILE, today=TODAY)
        self.assertEqual(result["actions"][0]["action"], "skip")
        self.assertIn("succeeded", result["actions"][0]["reason"])

    def test_timeout_twice_returns_retry_failed(self) -> None:
        self._payment(2500, "2026-12-03")
        self.mcp.timeout_times = 2
        result = pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY, apply=True)
        self.assertEqual(result["actions"][0]["action"], "retry_failed")

    def test_timeout_once_recovers(self) -> None:
        self._payment(2500, "2026-12-03")
        self.mcp.timeout_times = 1
        result = pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY, apply=True)
        self.assertEqual(result["actions"][0]["action"], "remind")
        self.assertIsNotNone(result["actions"][0]["new_payment_url"])

    def test_response_is_json_serializable_with_required_keys(self) -> None:
        self._payment(2500, "2026-12-03")
        result = pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY)
        payload = json.loads(json.dumps(result, ensure_ascii=False))
        self.assertEqual(set(payload), {"checked", "overdue", "actions", "summary"})
        for action in payload["actions"]:
            self.assertEqual(
                set(action),
                {"payment_id", "strategy", "action", "reason", "new_payment_url", "message_text"},
            )

    def test_summary_counts_actions(self) -> None:
        self._payment(2500, "2026-12-03")
        self._payment(80000, "2026-12-02")
        result = pipeline.check_overdue(self.store, self.mcp, PROFILE, today=TODAY)
        self.assertIn("Проверено платежей: 2", result["summary"])
        self.assertIn("Эскалировано: 1", result["summary"])


class StrategyUnitTests(unittest.TestCase):
    def test_threshold_wins_over_days(self) -> None:
        decision = logic.strategy_for(
            {"id": "p1", "amount": {"value": "60000.00"}, "created_at": "2026-12-04T00:00:00Z"},
            PROFILE, due_date="2026-12-04", today=TODAY,
        )
        self.assertEqual(decision["strategy"], "escalate")

    def test_created_at_fallback_is_reported(self) -> None:
        decision = logic.strategy_for(
            {"id": "p1", "amount": {"value": "100.00"}, "created_at": "2026-12-01T00:00:00Z"},
            PROFILE, due_date=None, today=TODAY,
        )
        self.assertEqual(decision["overdue_days"], 4)
        self.assertIn("срок оплаты неизвестен", decision["reason"])

    def test_refund_request_escalates(self) -> None:
        decision = logic.strategy_for(
            {"id": "p1", "amount": {"value": "100.00"}, "created_at": "2026-12-04T00:00:00Z"},
            PROFILE, due_date="2026-12-04", refund_requested=True, today=TODAY,
        )
        self.assertEqual(decision["strategy"], "escalate")

    def test_reminder_window(self) -> None:
        self.assertTrue(logic.reminder_allowed(None))
        self.assertFalse(logic.reminder_allowed("2026-12-05T08:00:00Z"))
        self.assertTrue(logic.reminder_allowed("2026-12-03T08:00:00Z"))


if __name__ == "__main__":
    unittest.main()
