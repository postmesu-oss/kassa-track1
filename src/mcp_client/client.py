"""Клиент MCP-сервера ЮKassa.

Работает поверх Streamable HTTP (JSON-RPC 2.0) и не требует SDK:
транспорт — стандартная библиотека. Тот же интерфейс реализует
``MockYooKassa`` — он используется в тестах и при отладке без сети.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import uuid
from typing import Any

DEFAULT_URL = "https://mcp.yookassa.ru/hackathon"
PROTOCOL_VERSION = "2025-06-18"


class MCPError(RuntimeError):
    """Ошибка транспорта или инструмента MCP-сервера."""


class YooKassaMCP:
    """Тонкая обёртка над инструментами сервера ЮKassa."""

    def __init__(
        self,
        url: str | None = None,
        token: str | None = None,
        timeout: float = 60.0,
        transport: "Transport | None" = None,
    ) -> None:
        self.url = url or os.environ.get("YOOKASSA_MCP_URL", DEFAULT_URL)
        self.token = token or os.environ.get("MCP_YOOKASSA_API_KEY", "")
        self.timeout = timeout
        self._transport = transport or HttpTransport(self.url, self.token, timeout)
        self._initialized = False

    # --- транспорт -----------------------------------------------------
    def initialize(self) -> dict[str, Any]:
        if self._initialized:
            return {"already": True}
        result = self._transport.rpc(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "kassa-track1", "version": "1.0.0"},
            },
        )
        self._transport.notify("notifications/initialized", {})
        self._initialized = True
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        self.initialize()
        return self._transport.rpc("tools/list", {}).get("tools", [])

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        self.initialize()
        raw = self._transport.rpc(
            "tools/call", {"name": name, "arguments": arguments or {}}
        )
        if raw.get("isError"):
            raise MCPError(_text_of(raw))
        structured = raw.get("structuredContent")
        if isinstance(structured, dict):
            return structured
        text = _text_of(raw)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"raw": text}

    # --- инструменты ---------------------------------------------------
    def create_payment(
        self,
        amount: dict[str, str],
        description: str | None = None,
        receipt: dict[str, Any] | None = None,
        save_payment_method: str | None = None,
        payment_method_id: str | None = None,
        gateway_id: str | None = None,
    ) -> dict[str, Any]:
        args: dict[str, Any] = {"amount": amount}
        for key, value in (
            ("description", description),
            ("receipt", receipt),
            ("save_payment_method", save_payment_method),
            ("payment_method_id", payment_method_id),
            ("gateway_id", gateway_id),
        ):
            if value is not None:
                args[key] = value
        return self.call_tool("create_payment", args)

    def get_payment(self, payment_id: str) -> dict[str, Any]:
        return self.call_tool("get_payment", {"id": payment_id})

    def get_payments(self, **filters: Any) -> dict[str, Any]:
        return self.call_tool("get_payments", {k: v for k, v in filters.items() if v is not None})

    def create_invoice(
        self,
        amount: dict[str, str],
        cart: list[dict[str, Any]],
        expires_at: str,
        description: str | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        args: dict[str, Any] = {"amount": amount, "cart": cart, "expires_at": expires_at}
        if description is not None:
            args["description"] = description
        if receipt is not None:
            args["receipt"] = receipt
        return self.call_tool("create_invoice", args)

    def get_invoice(self, invoice_id: str) -> dict[str, Any]:
        return self.call_tool("get_invoice", {"id": invoice_id})

    def create_refund(
        self,
        payment_id: str,
        amount: dict[str, str],
        description: str | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        args: dict[str, Any] = {"payment_id": payment_id, "amount": amount}
        if description is not None:
            args["description"] = description
        if receipt is not None:
            args["receipt"] = receipt
        return self.call_tool("create_refund", args)

    def get_refund(self, refund_id: str) -> dict[str, Any]:
        return self.call_tool("get_refund", {"id": refund_id})

    def get_refunds(self, **filters: Any) -> dict[str, Any]:
        return self.call_tool("get_refunds", {k: v for k, v in filters.items() if v is not None})

    def get_receipts(self, **filters: Any) -> dict[str, Any]:
        return self.call_tool("get_receipts", {k: v for k, v in filters.items() if v is not None})


def _text_of(raw: dict[str, Any]) -> str:
    content = raw.get("content") or []
    parts = [c.get("text", "") for c in content if isinstance(c, dict)]
    return "\n".join(p for p in parts if p)


class Transport:
    """Интерфейс транспорта — чтобы подменять HTTP на mock в тестах."""

    def rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def notify(self, method: str, params: dict[str, Any]) -> None:
        raise NotImplementedError


class HttpTransport(Transport):
    """Streamable HTTP: POST JSON-RPC, ответ может прийти как SSE."""

    def __init__(self, url: str, token: str, timeout: float = 60.0) -> None:
        self.url = url
        self.token = token
        self.timeout = timeout
        self.session_id: str | None = None

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        return headers

    def _post(self, payload: dict[str, Any]) -> str:
        request = urllib.request.Request(
            self.url,
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                self.session_id = response.headers.get("Mcp-Session-Id") or self.session_id
                return response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            raise MCPError(f"HTTP {exc.code} на {self.url}: {body[:500]}") from None
        except urllib.error.URLError as exc:
            raise MCPError(f"Нет связи с {self.url}: {exc.reason}") from None

    def rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        payload = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": method, "params": params}
        body = self._post(payload)
        message = parse_message(body)
        if message is None:
            raise MCPError(f"Пустой ответ на {method}: {body[:300]}")
        if "error" in message:
            raise MCPError(f"{method}: {message['error']}")
        return message.get("result", {})

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._post({"jsonrpc": "2.0", "method": method, "params": params})


def parse_message(body: str) -> dict[str, Any] | None:
    """Разбирает и обычный JSON, и SSE-поток (``data: {...}``)."""
    body = body.strip()
    if not body:
        return None
    if body.startswith("{"):
        return json.loads(body)
    result = None
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            chunk = line[5:].strip()
            if chunk and chunk != "[DONE]":
                result = json.loads(chunk)
    return result


class MockYooKassa:
    """Локальная заглушка MCP-сервера ЮKassa.

    Повторяет наблюдаемое поведение хакатонного стенда: платёж создаётся в
    статусе ``pending``, чек появляется только после оплаты, сумма возвратов
    не может превысить платёж, ``create_invoice`` требует ``cart`` и
    ``expires_at``.
    """

    def __init__(self, require_receipt: bool = True) -> None:
        self.payments: dict[str, dict[str, Any]] = {}
        self.invoices: dict[str, dict[str, Any]] = {}
        self.refunds: dict[str, dict[str, Any]] = {}
        self.receipts: list[dict[str, Any]] = []
        self.require_receipt = require_receipt
        self.calls: list[tuple[str, dict[str, Any]]] = []
        # сколько первых вызовов create_payment «упадёт» по таймауту
        self.timeout_times = 0

    # --- служебное -----------------------------------------------------
    def initialize(self) -> dict[str, Any]:
        return {"provider": "mock", "receipts_required": self.require_receipt}

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {"name": name}
            for name in (
                "create_payment",
                "get_payment",
                "get_payments",
                "create_invoice",
                "get_invoice",
                "create_refund",
                "get_refund",
                "get_refunds",
                "get_receipts",
            )
        ]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((name, arguments or {}))
        handler = getattr(self, name, None)
        if handler is None:
            raise MCPError(f"Неизвестный инструмент: {name}")
        return handler(**(arguments or {}))

    def pay(self, payment_id: str, method_id: str | None = None) -> dict[str, Any]:
        """Тестовое «оплатить» — в реальном стенде это делает человек."""
        payment = self.payments[payment_id]
        payment["status"] = "succeeded"
        if method_id:
            payment["payment_method_id"] = method_id
        receipt = payment.get("_receipt")
        if receipt:
            self.receipts.append(
                {
                    "id": f"rcpt-{len(self.receipts) + 1}",
                    "type": "payment",
                    "payment_id": payment_id,
                    "status": "succeeded",
                    "items": receipt.get("items", []),
                    "fiscal_document_number": str(1000 + len(self.receipts)),
                }
            )
        return payment

    # --- инструменты ---------------------------------------------------
    def create_payment(
        self,
        amount: dict[str, str],
        description: str | None = None,
        receipt: dict[str, Any] | None = None,
        save_payment_method: str | None = None,
        payment_method_id: str | None = None,
        gateway_id: str | None = None,
    ) -> dict[str, Any]:
        if self.timeout_times > 0:
            self.timeout_times -= 1
            raise MCPError("таймаут create_payment (10 с)")
        _require_amount(amount)
        if self.require_receipt and receipt is None:
            raise MCPError("receipt обязателен: в магазине включён режим проверки чеков")
        if receipt is not None:
            errors = validate_receipt(receipt)
            if errors:
                raise MCPError("Некорректный чек: " + "; ".join(errors))
        if payment_method_id and payment_method_id not in {
            p.get("payment_method_id") for p in self.payments.values()
        }:
            raise MCPError(f"Сохранённый способ оплаты не найден: {payment_method_id}")
        payment_id = str(uuid.uuid4())
        payment = {
            "id": payment_id,
            "status": "pending" if not payment_method_id else "succeeded",
            "amount": amount,
            "description": description or "",
            "created_at": "2026-12-05T00:00:00.000Z",
            "confirmation_url": f"https://yoomoney.ru/checkout/payments/v2/contract?orderId={payment_id}",
            "_receipt": receipt,
            "_save": save_payment_method,
        }
        if payment_method_id:
            payment["payment_method_id"] = payment_method_id
        self.payments[payment_id] = payment
        return _public_payment(payment)

    def get_payment(self, id: str) -> dict[str, Any]:
        return _public_payment(self._payment(id))

    def get_payments(self, limit: int | None = None, status: str | None = None, **_: Any) -> dict[str, Any]:
        items = [_public_payment(p) for p in self.payments.values()]
        if status:
            items = [i for i in items if i["status"] == status]
        return {"items": items[: limit or 10]}

    def create_invoice(
        self,
        amount: dict[str, str],
        cart: list[dict[str, Any]] | None = None,
        expires_at: str | None = None,
        description: str | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        _require_amount(amount)
        if not cart:
            raise MCPError("cart обязателен: перечислите позиции счёта")
        if not expires_at:
            raise MCPError("expires_at обязателен: до какого момента счёт можно оплатить")
        if receipt is not None and self.require_receipt:
            errors = validate_receipt(receipt)
            if errors:
                raise MCPError("Некорректный чек: " + "; ".join(errors))
        invoice_id = f"in-{uuid.uuid4()}"
        invoice = {
            "id": invoice_id,
            "status": "pending",
            "amount": amount,
            "url": f"https://yookassa.ru/my/i/{invoice_id}/a",
            "description": description or "",
            "expires_at": expires_at,
        }
        self.invoices[invoice_id] = invoice
        return dict(invoice)

    def get_invoice(self, id: str) -> dict[str, Any]:
        if id not in self.invoices:
            raise MCPError(f"Счёт не найден: {id}")
        return dict(self.invoices[id])

    def create_refund(
        self,
        payment_id: str,
        amount: dict[str, str],
        description: str | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payment = self._payment(payment_id)
        if payment["status"] != "succeeded":
            raise MCPError("Возврат возможен только по успешному платежу")
        _require_amount(amount)
        refunded = sum(
            _to_kopecks(r["amount"]) for r in self.refunds.values() if r["payment_id"] == payment_id
        )
        if _to_kopecks(amount) + refunded > _to_kopecks(payment["amount"]):
            raise MCPError("Сумма возвратов превышает сумму платежа")
        remaining = _to_kopecks(payment["amount"]) - refunded - _to_kopecks(amount)
        if 0 < remaining <= 100:
            # так ведёт себя стенд: остаток после частичного возврата должен
            # быть больше 1 ₽, иначе доступен только полный возврат
            raise MCPError(
                "Остаток после частичного возврата должен быть больше 1 ₽. "
                "Можно сделать полный возврат."
            )
        if receipt is not None:
            errors = validate_receipt(receipt)
            if errors:
                raise MCPError("Некорректный чек возврата: " + "; ".join(errors))
            if _to_kopecks_from_items(receipt) != _to_kopecks(amount):
                raise MCPError("Итог чека возврата не совпадает с суммой возврата")
        refund_id = str(uuid.uuid4())
        refund = {
            "id": refund_id,
            "payment_id": payment_id,
            "status": "succeeded",
            "amount": amount,
            "description": description or "",
            "created_at": "2026-12-05T00:00:00.000Z",
        }
        self.refunds[refund_id] = refund
        return dict(refund)

    def get_refund(self, id: str) -> dict[str, Any]:
        if id not in self.refunds:
            raise MCPError(f"Возврат не найден: {id}")
        return dict(self.refunds[id])

    def get_refunds(self, payment_id: str | None = None, limit: int | None = None, **_: Any) -> dict[str, Any]:
        items = list(self.refunds.values())
        if payment_id:
            items = [r for r in items if r["payment_id"] == payment_id]
        return {"items": items[: limit or 10]}

    def get_receipts(self, payment_id: str | None = None, refund_id: str | None = None, **_: Any) -> dict[str, Any]:
        if payment_id and refund_id:
            raise MCPError("Передайте либо payment_id, либо refund_id")
        items = self.receipts
        if payment_id:
            items = [r for r in items if r.get("payment_id") == payment_id]
        if refund_id:
            items = [r for r in items if r.get("refund_id") == refund_id]
        return {"items": items}

    # --- внутреннее ----------------------------------------------------
    def _payment(self, payment_id: str) -> dict[str, Any]:
        if payment_id not in self.payments:
            raise MCPError(f"Платёж не найден: {payment_id}")
        return self.payments[payment_id]


def _public_payment(payment: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in payment.items() if not k.startswith("_")}


def _require_amount(amount: dict[str, str]) -> None:
    if not isinstance(amount, dict) or "value" not in amount or "currency" not in amount:
        raise MCPError("amount должен содержать value и currency")
    if not str(amount["value"]).replace(".", "", 1).isdigit():
        raise MCPError("amount.value должен быть числом с точкой: например 2500.00")


def _to_kopecks(amount: dict[str, str]) -> int:
    return int(round(float(amount["value"]) * 100))


def _to_kopecks_from_items(receipt: dict[str, Any]) -> int:
    total = 0
    for item in receipt.get("items", []):
        price = float(item["amount"]["value"])
        total += int(round(price * float(item.get("quantity", 1)) * 100))
    return total


def validate_receipt(receipt: dict[str, Any]) -> list[str]:
    """Проверяет обязательные поля чека по 54-ФЗ (как их требует стенд)."""
    errors: list[str] = []
    customer = receipt.get("customer") or {}
    if not customer.get("email") and not customer.get("phone"):
        errors.append("customer.email или customer.phone обязателен")
    items = receipt.get("items") or []
    if not items:
        errors.append("items не может быть пустым")
    if len(items) > 100:
        errors.append("items: не более 100 позиций")
    for index, item in enumerate(items, start=1):
        prefix = f"items[{index}]"
        if not item.get("description"):
            errors.append(f"{prefix}.description обязателен")
        amount = item.get("amount") or {}
        if not amount.get("value") or not amount.get("currency"):
            errors.append(f"{prefix}.amount.value и amount.currency обязательны")
        if item.get("vat_code") is None:
            errors.append(f"{prefix}.vat_code обязателен")
        if item.get("quantity") is None:
            errors.append(f"{prefix}.quantity обязателен")
        if item.get("measure") != "piece":
            errors.append(f"{prefix}.measure: поддерживается только piece")
        if not item.get("payment_subject"):
            errors.append(f"{prefix}.payment_subject обязателен")
        if not item.get("payment_mode"):
            errors.append(f"{prefix}.payment_mode обязателен")
    if receipt.get("internet") is None:
        errors.append("internet обязателен")
    if receipt.get("tax_system_code") is None:
        errors.append("tax_system_code обязателен")
    return errors
