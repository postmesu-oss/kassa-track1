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

## Что выяснилось на живом стенде (проверено, не из документации)

Все пункты воспроизводятся скриптом `python scripts/live_check.py`.

1. **Списки отстают.** `get_payments` и `get_refunds` могут не показывать
   только что созданный объект несколько секунд. Надёжно — читать по `id`
   (`get_payment`, `get_refund`) или повторить чтение списка.
2. **Частичный возврат с остатком ≤ 1 ₽ запрещён.** На платеже 1,00 ₽ возврат
   0,50 ₽ отклоняется: «the remaining amount after a partial refund should be
   more than 1 ruble. You can make a full refund». Полный возврат проходит.
3. **Неудачная попытка возврата оставляет запись.** После отклонённого
   `create_refund` в `get_refunds` появляется возврат со статусом `canceled`.
   Поэтому остаток считаем только по `succeeded`, иначе сумма занижается.
4. **Счёт после оплаты** переходит в `succeeded` и отдаёт
   `payment_details: {id, status}` — это связь счёта с платежом, по ней
   подтягиваются чеки.
5. **Чек возврата** создаётся в статусе `pending` и становится `succeeded`
   позже; чек платежа приходит с фискальными реквизитами
   (`fiscal_document_number`, `fiscal_storage_number`, `fiscal_attribute`).
6. **Без чека платёж не создаётся**, пока в магазине включён режим проверки
   чеков: `invalid_request · Receipt is missing or illegal`.

7. **Ссылка на оплату живёт около часа.** Платежи в статусе `pending`
   автоматически переходят в `canceled`: через 16 минут платёж ещё `pending`,
   через 66 — уже `canceled`. Для демо это значит: seed-скрипт запускается
   непосредственно перед показом, а не за сутки.
