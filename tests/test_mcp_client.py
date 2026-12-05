"""Тесты MCP-клиента на локальной заглушке (без сети)."""

from __future__ import annotations

import unittest

from src.agent import logic
from src.mcp_client.client import MCPError, MockYooKassa


def receipt(amount: str = "2500.00") -> dict:
    return logic.build_receipt(
        customer_email="buyer@example.com",
        items=[logic.receipt_item("Онлайн-консультация", amount)],
    )


class MockPaymentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mcp = MockYooKassa()

    def test_create_payment_returns_pending_with_url(self) -> None:
        payment = self.mcp.create_payment(
            amount={"value": "1.00", "currency": "RUB"},
            description="Smoke",
            receipt=receipt("1.00"),
        )
        self.assertEqual(payment["status"], "pending")
        self.assertIn("confirmation_url", payment)
        self.assertTrue(payment["id"])

    def test_receipt_is_required(self) -> None:
        with self.assertRaisesRegex(MCPError, "receipt"):
            self.mcp.create_payment(amount={"value": "1.00", "currency": "RUB"})

    def test_invalid_receipt_is_rejected(self) -> None:
        bad = {"customer": {"email": "buyer@example.com"}, "items": [
            {"description": "Услуга", "amount": {"value": "1.00", "currency": "RUB"}}
        ]}
        with self.assertRaisesRegex(MCPError, "vat_code"):
            self.mcp.create_payment(amount={"value": "1.00", "currency": "RUB"}, receipt=bad)

    def test_receipts_appear_only_after_payment(self) -> None:
        payment = self.mcp.create_payment(
            amount={"value": "1.00", "currency": "RUB"}, receipt=receipt("1.00")
        )
        self.assertEqual(self.mcp.get_receipts(payment_id=payment["id"])["items"], [])
        self.mcp.pay(payment["id"])
        receipts = self.mcp.get_receipts(payment_id=payment["id"])["items"]
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]["status"], "succeeded")

    def test_refund_cannot_exceed_payment(self) -> None:
        payment = self.mcp.create_payment(
            amount={"value": "100.00", "currency": "RUB"}, receipt=receipt("100.00")
        )
        self.mcp.pay(payment["id"])
        self.mcp.create_refund(
            payment_id=payment["id"], amount={"value": "60.00", "currency": "RUB"}
        )
        with self.assertRaisesRegex(MCPError, "превышает"):
            self.mcp.create_refund(
                payment_id=payment["id"], amount={"value": "50.00", "currency": "RUB"}
            )

    def test_partial_refund_must_leave_more_than_one_ruble(self) -> None:
        """Поведение стенда: остаток после частичного возврата > 1 ₽."""
        payment = self.mcp.create_payment(
            amount={"value": "1.00", "currency": "RUB"}, receipt=receipt("1.00")
        )
        self.mcp.pay(payment["id"])
        with self.assertRaisesRegex(MCPError, "полный возврат"):
            self.mcp.create_refund(
                payment_id=payment["id"], amount={"value": "0.50", "currency": "RUB"}
            )

    def test_partial_refund_then_full(self) -> None:
        payment = self.mcp.create_payment(
            amount={"value": "100.00", "currency": "RUB"}, receipt=receipt("100.00")
        )
        self.mcp.pay(payment["id"])
        self.mcp.create_refund(payment_id=payment["id"], amount={"value": "40.00", "currency": "RUB"})
        self.mcp.create_refund(payment_id=payment["id"], amount={"value": "60.00", "currency": "RUB"})
        self.assertEqual(len(self.mcp.get_refunds(payment_id=payment["id"])["items"]), 2)

    def test_invoice_requires_cart_and_expiry(self) -> None:
        with self.assertRaisesRegex(MCPError, "cart"):
            self.mcp.create_invoice(amount={"value": "10.00", "currency": "RUB"})
        with self.assertRaisesRegex(MCPError, "expires_at"):
            self.mcp.create_invoice(
                amount={"value": "10.00", "currency": "RUB"},
                cart=[{"description": "Услуга", "price": {"value": "10.00", "currency": "RUB"}, "quantity": 1}],
            )

    def test_invoice_created_with_valid_params(self) -> None:
        invoice = self.mcp.create_invoice(
            amount={"value": "10.00", "currency": "RUB"},
            cart=[{"description": "Услуга", "price": {"value": "10.00", "currency": "RUB"}, "quantity": 1}],
            expires_at="2026-12-20T23:59:59Z",
            receipt=receipt("10.00"),
        )
        self.assertEqual(invoice["status"], "pending")
        self.assertIn("url", invoice)

    def test_recurring_charge_with_saved_method(self) -> None:
        first = self.mcp.create_payment(
            amount={"value": "399.00", "currency": "RUB"},
            receipt=receipt("399.00"),
            save_payment_method="required",
        )
        self.mcp.pay(first["id"], method_id="pm-123")
        again = self.mcp.create_payment(
            amount={"value": "399.00", "currency": "RUB"},
            receipt=receipt("399.00"),
            payment_method_id="pm-123",
        )
        self.assertEqual(again["status"], "succeeded")

    def test_receipts_filters_are_exclusive(self) -> None:
        with self.assertRaisesRegex(MCPError, "либо"):
            self.mcp.get_receipts(payment_id="a", refund_id="b")


if __name__ == "__main__":
    unittest.main()
