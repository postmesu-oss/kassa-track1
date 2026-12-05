-- Схема локального состояния агента.
-- SQLite по умолчанию; для Postgres типы совместимы (TEXT/INTEGER/REAL).

PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS clients (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    profile       TEXT NOT NULL,
    shop_id       TEXT,
    contact_email TEXT,
    contact_phone TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- kind: payment (ссылка на оплату) | invoice (счёт)
CREATE TABLE IF NOT EXISTS invoices (
    id             TEXT PRIMARY KEY,
    client_id      TEXT NOT NULL REFERENCES clients(id),
    kind           TEXT NOT NULL,
    mcp_id         TEXT NOT NULL,
    amount_kopecks INTEGER NOT NULL,
    currency       TEXT NOT NULL DEFAULT 'RUB',
    description    TEXT,
    status         TEXT NOT NULL DEFAULT 'pending',
    due_date       TEXT,
    pay_url        TEXT,
    receipt_json   TEXT,
    created_at     TEXT NOT NULL,
    paid_at        TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS invoices_mcp_id ON invoices(mcp_id);

CREATE TABLE IF NOT EXISTS refunds (
    id             TEXT PRIMARY KEY,
    invoice_id     TEXT NOT NULL REFERENCES invoices(id),
    mcp_id         TEXT NOT NULL,
    amount_kopecks INTEGER NOT NULL,
    status         TEXT NOT NULL DEFAULT 'succeeded',
    description    TEXT,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subscriptions (
    id                TEXT PRIMARY KEY,
    client_id         TEXT NOT NULL REFERENCES clients(id),
    amount_kopecks    INTEGER NOT NULL,
    description       TEXT NOT NULL,
    period            TEXT NOT NULL,
    next_charge_at    TEXT NOT NULL,
    payment_method_id TEXT NOT NULL,
    active            INTEGER NOT NULL DEFAULT 1,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reminders (
    id         TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL REFERENCES invoices(id),
    kind       TEXT NOT NULL,
    channel    TEXT NOT NULL,
    text       TEXT NOT NULL,
    sent_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT NOT NULL DEFAULT (datetime('now')),
    kind    TEXT NOT NULL,
    payload TEXT
);
