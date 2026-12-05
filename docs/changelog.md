# Журнал изменений

Ведём по фактам: что добавили, что поменяли, что удалили, что проверили.
Каждое изменение — отдельный коммит с зелёным CI.

## 2026-12-05 · трек 1: сценарий просрочек

Добавлено:
- `src/agent/pipeline.py` — прогон `get_payments → get_payment → стратегия →
  create_payment → JSON-отчёт`;
- промпты `system`, `classify_payment`, `generate_reminder`, `summary`,
  `few_shots` и `docs/prompts.md` с расхождениями брифа и стенда;
- `logic.strategy_for`, `overdue_by`, `reminder_allowed`, `reminder_body`
  (тона friendly/formal/neutral);
- CLI `overdue` (`--apply`, `--json`, `--use-llm`), кнопка и лог
  MCP→LLM→ACTION в Streamlit;
- тесты `tests/test_pipeline.py` — 17 кейсов.

Изменено:
- `tools.yaml` приведён к реальному `tools/list` (алиасы `get_payments_list`,
  `get_refunds_list`);
- `configs/*.yaml` — добавлены `brand_name`, `threshold_amount`, `overdue_days`,
  `schedule_days`, `tone`.

Проверено:
- холостой и боевой прогон против тестового магазина;
- повторный прогон идемпотентен (свои ссылки не напоминаются, окно 24 ч);
- таймаут `create_payment`: один повтор, затем `retry_failed`.

## 2026-12-05 · база трека

Добавлено: MCP-клиент на stdlib + `MockYooKassa`, схема SQLite и хранилище,
планировщик (сверка, напоминания, автоплатежи), нотификаторы email/telegram,
CLI, Streamlit-стенд, Dockerfile и docker-compose, 26 тестов, CI.

## Правило

Любая новинка, изменение поведения, удаление функции или новый тест попадают
сюда и в коммит. Секреты — никогда (см. `docs/security.md`).
