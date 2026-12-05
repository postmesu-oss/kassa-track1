# Примеры (few-shot)

## 1. Список просрочки

Пользователь: «Покажи просрочку за последние 3 дня».

Действия: `get_payments(status="pending", created_at_gte=<now-3d>, limit=50)`.
Ответ: список платежей + сводка. Инструмента `get_payments_list` не существует.

## 2. Напоминание по конкретному платежу

Пользователь: «Напомни клиенту по платежу 32a5ef40-…».

1. `get_payment(id="32a5ef40-…")`.
2. `status="pending"` → классификация → `create_payment(amount, description="Просрочка по 32a5ef40-…", receipt)`.
3. Ответ: `action="remind"`, `new_payment_url`, `message_text`.
4. `status="succeeded"` → `action="skip"`, `reason="уже оплачен"`.

## 3. Сводка за неделю

Пользователь: «Сделай сводку за неделю».

Действия: `get_payments(status="pending", created_at_gte=<now-7d>, limit=100)`
→ классификация всех → `summary`.

## 4. Крупная сумма

Платёж 80 000 ₽, просрочка 5 дней, `threshold_amount=50 000`.

Ответ: `action="escalate"`, `reason="сумма 80 000 ₽ выше порога 50 000 ₽"`,
`recommended_next_step="позвонить клиенту и подтвердить намерение оплатить"`.
Платёж не создаётся.

## 5. Таймаут

`create_payment` не ответил за 10 с → повтор один раз → снова нет ответа →
`action="retry_failed"`, `reason="таймаут create_payment дважды"`.
