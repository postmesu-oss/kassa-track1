"""Веб-стенд для демо: счета, просрочка, напоминания, логи MCP.

Запуск: ``python -m src.main serve`` или ``streamlit run src/web/app.py``.
"""

from __future__ import annotations

import io
import json
import logging
import os
from datetime import date

import streamlit as st

from src.agent import pipeline
from src.config import load_profile
from src.db.store import Store
from src.mcp_client.client import YooKassaMCP
from src.scheduler import jobs

st.set_page_config(page_title="Агент сбора платежей", page_icon="₽", layout="wide")


@st.cache_resource
def get_store() -> Store:
    return Store(os.environ.get("DB_PATH", "./data/kassa.db"))


store = get_store()

st.title("Агент сбора платежей · ЮKassa MCP")
st.caption("Трек 1 · тестовый магазин хакатона. Деньги не списываются.")

invoices = store.list_invoices()
total = sum(i["amount_kopecks"] for i in invoices) / 100
paid = sum(i["amount_kopecks"] for i in invoices if i["status"] == "paid") / 100
overdue = [i for i in invoices if i["status"] == "overdue"]

col1, col2, col3, col4 = st.columns(4)
col1.metric("Счетов", len(invoices))
col2.metric("Выставлено, ₽", f"{total:,.0f}".replace(",", " "))
col3.metric("Оплачено, ₽", f"{paid:,.0f}".replace(",", " "))
col4.metric("Просрочено", len(overdue))

st.subheader("Счета")
if invoices:
    st.dataframe(
        [
            {
                "ID": i["id"],
                "Клиент": i["client_id"],
                "Описание": i["description"],
                "Сумма": i["amount_kopecks"] / 100,
                "Статус": i["status"],
                "Срок": i.get("due_date"),
                "Ссылка": i.get("pay_url"),
            }
            for i in invoices
        ],
        use_container_width=True,
        hide_index=True,
    )
else:
    st.info("Пусто. Запустите `python -m src.main seed` или создайте счёт.")

# --- Трек 1: проверка просрочки ---------------------------------------
st.subheader("Проверка просрочки")
profile_name = st.selectbox("Профиль клиента", ["client_A", "client_B"])
apply_changes = st.checkbox("Создавать ссылки и отправлять напоминания", value=False)

if st.button("Проверить просрочки", type="primary"):
    profile = load_profile(profile_name, "configs")
    log_buffer = io.StringIO()
    handler = logging.StreamHandler(log_buffer)
    handler.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", "%H:%M:%S"))
    pipeline.LOG.handlers = [handler]
    pipeline.LOG.setLevel(logging.INFO)
    pipeline.LOG.propagate = False

    with st.spinner("Спрашиваю ЮKassa…"):
        result = pipeline.check_overdue(
            store, YooKassaMCP(), profile, today=date.today(), apply=apply_changes
        )

    st.success(result["summary"])
    st.json(result)
    with st.expander("Логи MCP → LLM → ACTION", expanded=True):
        st.code(log_buffer.getvalue() or "лог пуст", language="text")

st.subheader("Очередь напоминаний")
queue = jobs.build_reminder_queue(store)
st.write(f"К отправке: **{len(queue)}**")
for item in queue:
    with st.expander(f"{item['client_id']} · {item['kind']} · {item['invoice_id']}"):
        st.write(item["text"])

with st.expander("Чеки из ЮKassa"):
    if st.button("Показать чеки"):
        try:
            st.json(YooKassaMCP().get_receipts(limit=10))
        except Exception as exc:  # noqa: BLE001
            st.error(f"Не удалось получить чеки: {exc}")
