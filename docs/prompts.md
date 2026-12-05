# Промпты: что взято из брифа и что пришлось поправить

Бриф описывал «идеальный» MCP ЮKassa из публичной документации. Наш стенд
отвечает иначе, поэтому промпты и `tools.yaml` приведены к реальному
`tools/list`. Ниже — все расхождения, чтобы не искать их на демо.

| В брифе | На стенде | Что сделали |
|---|---|---|
| `get_payments_list` | `get_payments` | переименовали; алиас зафиксирован в `tools.yaml` |
| `create_payment(amount, description, capture, confirmation, metadata)` | `amount`, `description`, **`receipt`**, `save_payment_method`, `payment_method_id`, `gateway_id` | убрали `capture`/`confirmation`/`metadata`; `receipt` сделали обязательным |
| «возвраты через MCP недоступны» | `create_refund` есть на хакатоне | агент всё равно возвраты не делает — только человек (правило 6) |
| просрочка = сейчас − `created_at` | у платежа есть срок оплаты | считаем от `due_date`, `created_at` — только запасной вариант, и это видно в `reason` |
| «не создавай больше 2 платежей» | нечего ограничивать | правило оставили, добавили метку `Просрочка по {id}` в `description` и защиту от повторного напоминания по своим же ссылкам |
| стратегия `escalate` в конце списка | приоритет важен | явно: `escalate` > `firm` > `soft`, это в промпте и в `logic.strategy_for` |
| `tone`: friendly/formal/neutral | — | реализовано в `logic.reminder_body`, выбор через `configs/*.yaml` |

## Файлы

- `src/agent/prompts/system.md` — роль, инструменты, правила, формат JSON
- `src/agent/prompts/classify_payment.md` — soft/firm/escalate
- `src/agent/prompts/generate_reminder.md` — текст напоминания
- `src/agent/prompts/summary.md` — сводка владельцу
- `src/agent/prompts/few_shots.md` — примеры, чтобы модель не выдумывала инструменты
- `src/agent/tools.yaml` — контракт инструментов и алиасы

Код, который реализует эти правила без модели: `src/agent/pipeline.py`.
Модель подключается только для переписывания текста (`--use-llm`).
