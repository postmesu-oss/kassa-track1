# Какие MCP-вызовы и зачем

Все вызовы идут в `https://mcp.yookassa.ru/hackathon` (тестовый магазин
хакатона) с заголовком `Authorization: Bearer $MCP_YOOKASSA_API_KEY`.

| Инструмент | Где вызывается | Зачем |
|---|---|---|
| `create_invoice` | `src/main.py:cmd_invoice` | выставить счёт клиенту |
| `create_payment` (напоминание) | `src/agent/pipeline.py:_remind` | новая ссылка по просрочке, метка `Просрочка по {id}` |
| `create_payment` | `cmd_smoke`, `scheduler:charge_due_subscriptions` | разовая оплата и повторное списание |
| `get_payment` / `get_invoice` | `scheduler:sync_statuses` | узнать, оплачено ли |
| `get_payments` | `src/web/app.py`, сверки | список операций за период |
| `create_refund` | `cmd_refund` | полный/частичный возврат |
| `get_refunds` | `cmd_refund`, `logic.classify_payment` | посчитать остаток к возврату |
| `get_receipts` | `src/web/app.py` | показать чеки и фискальные реквизиты |

## Проверено на стенде

Создание платежа 1 ₽ с чеком (полный ответ сервера, сокращён):

```json
{"id": "32a5ef40-000f-5001-9000-11019d43ee52", "status": "pending",
 "amount": {"value": "1.00", "currency": "RUB"},
 "confirmation_url": "https://yoomoney.ru/checkout/payments/v2/contract?orderId=...",
 "description": "Smoke test", "created_at": "2026-12-05T..."}
```

Создание счёта (обратите внимание: `cart` и `expires_at` обязательны, в
публичной документации этого нет):

```json
{"id": "in-32a5edc5-0000-0050-a30a-f587ffac3ef2", "status": "pending",
 "amount": {"value": "1.00", "currency": "RUB"},
 "url": "https://yookassa.ru/my/i/.../a", "expires_at": "2026-12-12T00:00:00.000Z"}
```

## Что важно знать до вызова

- `receipt` обязателен при включённом режиме проверки чеков — а он включён
  по умолчанию. Без чека `create_payment` / `create_invoice` / `create_refund`
  вернут ошибку.
- `get_receipts` по `pending`-платежу возвращает `{"items": []}` — чек
  появляется только после оплаты. Это не ошибка.
- `get_payments` может отставать на мгновение после создания платежа: для
  чтения «сразу после записи» используйте `get_payment` по `id`.
- `create_invoice` требует `cart[]` и `expires_at`; сохранить способ оплаты
  (`save_payment_method`) можно только в `create_payment`.
- `payment_id` и `refund_id` в `get_receipts` взаимоисключающие.

## Соответствие публичной доке и стенду

| Публичная документация | Хакатонный MCP | Комментарий |
|---|---|---|
| `get_payments_list` | `get_payments` | имя другое |
| `get_refunds_list` | `get_refunds` | имя другое |
| `create_payment(confirmation, capture, metadata)` | `create_payment(receipt, …)` | этих параметров нет; связь через `description` |
| «возвраты недоступны» | `create_refund` есть | доступно только в версии для хакатона |
| «чеки недоступны» | `receipt` + `get_receipts` | режим проверки чеков включён по умолчанию |
| — | `create_invoice` требует `cart` и `expires_at` | в доке не описано |
