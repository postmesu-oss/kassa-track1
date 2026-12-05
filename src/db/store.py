"""Хранилище состояния: клиенты, счета, возвраты, подписки, напоминания."""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import date
from pathlib import Path
from typing import Any

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class Store:
    def __init__(self, path: str | None = None) -> None:
        self.path = path or os.environ.get("DB_PATH", "./data/kassa.db")
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    # --- клиенты -------------------------------------------------------
    def add_client(self, client_id: str, name: str, profile: str, shop_id: str | None = None,
                   email: str | None = None, phone: str | None = None) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO clients(id, name, profile, shop_id, contact_email, contact_phone)"
            " VALUES (?,?,?,?,?,?)",
            (client_id, name, profile, shop_id, email, phone),
        )
        self.conn.commit()

    def get_client(self, client_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM clients WHERE id=?", (client_id,)).fetchone()
        return dict(row) if row else None

    # --- счета и платежи -----------------------------------------------
    def add_invoice(
        self,
        client_id: str,
        kind: str,
        mcp_id: str,
        amount_kopecks: int,
        status: str,
        created_at: str,
        due_date: str | None = None,
        description: str | None = None,
        pay_url: str | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        invoice_id = f"inv_{uuid.uuid4().hex[:12]}"
        self.conn.execute(
            "INSERT INTO invoices(id, client_id, kind, mcp_id, amount_kopecks, description,"
            " status, due_date, pay_url, receipt_json, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                invoice_id,
                client_id,
                kind,
                mcp_id,
                amount_kopecks,
                description,
                status,
                due_date,
                pay_url,
                json.dumps(receipt, ensure_ascii=False) if receipt else None,
                created_at,
            ),
        )
        self.conn.commit()
        return self.get_invoice(invoice_id)

    def get_invoice(self, invoice_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
        return dict(row) if row else None

    def get_invoice_by_mcp_id(self, mcp_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM invoices WHERE mcp_id=?", (mcp_id,)).fetchone()
        return dict(row) if row else None

    def list_invoices(self, client_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM invoices WHERE 1=1"
        params: list[Any] = []
        if client_id:
            query += " AND client_id=?"
            params.append(client_id)
        if status:
            query += " AND status=?"
            params.append(status)
        query += " ORDER BY created_at DESC"
        return [dict(r) for r in self.conn.execute(query, params).fetchall()]

    def set_invoice_status(self, invoice_id: str, status: str, paid_at: str | None = None) -> None:
        self.conn.execute(
            "UPDATE invoices SET status=?, paid_at=COALESCE(?, paid_at) WHERE id=?",
            (status, paid_at, invoice_id),
        )
        self.conn.commit()

    # --- возвраты ------------------------------------------------------
    def add_refund(self, invoice_id: str, mcp_id: str, amount_kopecks: int, created_at: str,
                   description: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO refunds(id, invoice_id, mcp_id, amount_kopecks, description, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (f"rf_{uuid.uuid4().hex[:12]}", invoice_id, mcp_id, amount_kopecks, description, created_at),
        )
        self.conn.commit()

    def refunded_kopecks(self, invoice_id: str) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(amount_kopecks),0) AS total FROM refunds WHERE invoice_id=?",
            (invoice_id,),
        ).fetchone()
        return int(row["total"])

    # --- подписки ------------------------------------------------------
    def add_subscription(self, client_id: str, amount_kopecks: int, description: str,
                         period: str, next_charge_at: str, payment_method_id: str,
                         created_at: str) -> str:
        sub_id = f"sub_{uuid.uuid4().hex[:12]}"
        self.conn.execute(
            "INSERT INTO subscriptions(id, client_id, amount_kopecks, description, period,"
            " next_charge_at, payment_method_id, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (sub_id, client_id, amount_kopecks, description, period, next_charge_at,
             payment_method_id, created_at),
        )
        self.conn.commit()
        return sub_id

    def due_subscriptions(self, today: date) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM subscriptions WHERE active=1 AND next_charge_at<=? ORDER BY next_charge_at",
            (today.isoformat(),),
        ).fetchall()
        return [dict(r) for r in rows]

    def shift_subscription(self, sub_id: str, next_charge_at: str) -> None:
        self.conn.execute("UPDATE subscriptions SET next_charge_at=? WHERE id=?", (next_charge_at, sub_id))
        self.conn.commit()

    def deactivate_subscription(self, sub_id: str) -> None:
        self.conn.execute("UPDATE subscriptions SET active=0 WHERE id=?", (sub_id,))
        self.conn.commit()

    # --- напоминания ---------------------------------------------------
    def add_reminder(self, invoice_id: str, kind: str, channel: str, text: str, sent_at: str) -> None:
        self.conn.execute(
            "INSERT INTO reminders(id, invoice_id, kind, channel, text, sent_at) VALUES (?,?,?,?,?,?)",
            (f"rm_{uuid.uuid4().hex[:12]}", invoice_id, kind, channel, text, sent_at),
        )
        self.conn.commit()

    def last_reminder_at(self, invoice_id: str) -> str | None:
        row = self.conn.execute(
            "SELECT sent_at FROM reminders WHERE invoice_id=? ORDER BY sent_at DESC LIMIT 1",
            (invoice_id,),
        ).fetchone()
        return row["sent_at"] if row else None

    def list_reminders(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM reminders ORDER BY sent_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    # --- журнал --------------------------------------------------------
    def log(self, kind: str, payload: dict[str, Any] | None = None) -> None:
        self.conn.execute(
            "INSERT INTO events(kind, payload) VALUES (?,?)",
            (kind, json.dumps(payload or {}, ensure_ascii=False)),
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()
