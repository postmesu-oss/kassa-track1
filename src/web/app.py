"""Веб-стенд для демо: счета, напоминания, автоплатежи.

Запуск: ``python -m src.main serve`` или
``streamlit run src/web/app.py``.
"""

from __future__ import annotations

import os
from datetime import date

import streamlit as st

from src.agent import logic
from src.db.store import Store
from src.scheduler import jobs

st.set_page_config(page_title="Агент сбора платежей", page_icon="₽", layout="wide")


@st.cache_resource
def get_store() -> Store:
    return Store(os.environ.get("DB_PATH", "./data/kassa.db"))


store = get_store()

st.title("Агент сбора платежей · ЮKassa MCP")
st.caption("Тестовый магазин хакатона. Деньги не списываются.")

invoices = store.list_invoices()
today = date.today()

col1, col2, col3, col4 = st.columns(4)
total = sum(i["amount_kopecks"] for i in invoices) / 100
paid = sum(i["amount_kopecks"] for i in invoices if i["status"] == "paid") / 100
overdue = [i for i in invoices if i["status"] == "overdue"]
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

st.subheader("Напоминания")
queue = jobs.build_reminder_queue(store)
st.write(f"К отправке: **{len(queue)}**")
for item in queue:
    with st.expander(f"{item['client_id']} · {item['kind']} · {item['invoice_id']}"):
        st.write(item["text"])

st.subheader("Чеки")
if st.button("Показать чеки из ЮKassa"):
    from src.mcp_client.client import YooKassaMCP

    try:
        receipts = YooKassaMCP().get_receipts(limit=10)
        st.json(receipts)
    except Exception as exc:  # noqa: BLE001
        st.error(f"Не удалось получить чеки: {exc}")
