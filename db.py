"""Хранилище: склад аккаунтов, заказы, служебные значения (SQLite)."""
from __future__ import annotations

import sqlite3
import threading
import time

import config

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    login TEXT NOT NULL,
    password TEXT NOT NULL,
    extra TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'main',     -- main | bonus
    status TEXT NOT NULL DEFAULT 'free',   -- free | sold
    order_id TEXT,
    added_at INTEGER NOT NULL,
    sold_at INTEGER,
    UNIQUE(login, kind)
);
CREATE INDEX IF NOT EXISTS idx_accounts_kind_status ON accounts(kind, status);

-- Все аккаунты, которые когда-либо были на складе.
-- Нужна, чтобы случайно не загрузить проданный аккаунт повторно.
CREATE TABLE IF NOT EXISTS account_history (
    login TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'main',
    first_seen INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'free',   -- free | sold
    order_id TEXT,
    sold_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_account_history_status ON account_history(status);

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    buyer TEXT,
    amount INTEGER DEFAULT 1,
    price REAL DEFAULT 0,
    delivered INTEGER DEFAULT 0,
    status TEXT DEFAULT '',
    created_at INTEGER NOT NULL,
    delivered_at INTEGER,
    bonus_given INTEGER DEFAULT 0,
    bonus_order_id TEXT
);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS gshop_orders (
    order_id TEXT PRIMARY KEY,
    buyer TEXT DEFAULT '',
    title TEXT DEFAULT '',
    offer_id TEXT DEFAULT '',
    price REAL DEFAULT 0,
    created_at INTEGER NOT NULL,
    delivered_at INTEGER,
    reply_sent INTEGER DEFAULT 0,
    bonus_sent INTEGER DEFAULT 0,
    review_stars INTEGER DEFAULT 0,
    review_text TEXT DEFAULT '',
    admin_reviewed INTEGER DEFAULT 0
);
"""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(config.DB_PATH), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _lock:
        conn = _connect()
        try:
            conn.executescript(SCHEMA)
            # переносим текущий склад в историю (для баз, созданных до обновления)
            conn.execute(
                "INSERT OR IGNORE INTO account_history(login, kind, first_seen, last_seen, status, order_id, sold_at) "
                "SELECT login, kind, added_at, added_at, status, order_id, sold_at FROM accounts"
            )
        finally:
            conn.close()


# ===== склад =====

def _is_really_sold_row(status: str | None, order_id: str | None) -> bool:
    """Продан = есть реальный заказ. Служебные метки без заказа (LOT_MISSING и т.п.) не считаются."""
    return status == "sold" and bool(order_id) and str(order_id) != "LOT_MISSING"


def _history_upsert(conn, login: str, kind: str, status: str = "free",
                   order_id: str | None = None, sold_at: int | None = None) -> None:
    now = int(time.time())
    conn.execute(
        "INSERT INTO account_history(login, kind, first_seen, last_seen, status, order_id, sold_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(login) DO UPDATE SET "
        "  last_seen = excluded.last_seen, "
        "  kind = excluded.kind, "
        "  status = CASE WHEN account_history.status = 'sold' THEN 'sold' ELSE excluded.status END, "
        "  order_id = COALESCE(account_history.order_id, excluded.order_id), "
        "  sold_at = COALESCE(account_history.sold_at, excluded.sold_at)",
        (login, kind, now, now, status, order_id, sold_at),
    )


def check_accounts(rows: list[tuple[str, str, str]], kind: str = "main") -> dict:
    """Проверяет список перед загрузкой: что новое, что уже есть, что уже продано."""
    with _lock:
        conn = _connect()
        try:
            out = {"total": len(rows), "new": [], "existing": [], "sold": [], "duplicates": []}
            seen = set()
            for login, password, extra in rows:
                if login in seen:
                    out["duplicates"].append(login)
                    continue
                seen.add(login)
                hist = conn.execute(
                    "SELECT status, order_id FROM account_history WHERE login = ?", (login,)
                ).fetchone()
                if hist is not None and _is_really_sold_row(hist["status"], hist["order_id"]):
                    out["sold"].append(login)
                    continue
                exists = conn.execute(
                    "SELECT 1 FROM accounts WHERE login = ? LIMIT 1", (login,)
                ).fetchone()
                if exists is not None:
                    out["existing"].append(login)
                else:
                    out["new"].append(login)
            return out
        finally:
            conn.close()


def add_accounts(rows: list[tuple[str, str, str]], kind: str = "main") -> int:
    """Добавляет только новые и не проданные ранее аккаунты. Возвращает число добавленных."""
    now = int(time.time())
    added = 0
    with _lock:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            for login, password, extra in rows:
                hist = conn.execute(
                    "SELECT status, order_id FROM account_history WHERE login = ?", (login,)
                ).fetchone()
                if hist is not None and _is_really_sold_row(hist["status"], hist["order_id"]):
                    continue
                exists = conn.execute(
                    "SELECT 1 FROM accounts WHERE login = ? LIMIT 1", (login,)
                ).fetchone()
                if exists is not None:
                    continue
                conn.execute(
                    "INSERT INTO accounts(login, password, extra, kind, status, added_at) "
                    "VALUES (?, ?, ?, ?, 'free', ?)", (login, password, extra, kind, now)
                )
                _history_upsert(conn, login, kind, "free")
                added += 1
            conn.execute("COMMIT")
            return added
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()


def sync_accounts(rows: list[tuple[str, str, str]], kind: str) -> tuple[int, int]:
    """Приводит склад kind к списку из rows: лишние удаляет, недостающие добавляет.
    Статусы уже существующих (например, sold) сохраняются.
    Возвращает (добавлено, удалено)."""
    now = int(time.time())
    logins = {r[0] for r in rows}
    with _lock:
        conn = _connect()
        try:
            cur = conn.execute("SELECT login FROM accounts WHERE kind = ?", (kind,))
            old = {r["login"] for r in cur.fetchall()}
            removed = 0
            for login in old - logins:
                conn.execute("DELETE FROM accounts WHERE kind = ? AND login = ?", (kind, login))
                removed += 1
            added = 0
            skipped_sold = 0
            for login, password, extra in rows:
                if login in old:
                    conn.execute("UPDATE accounts SET password = ?, extra = ? WHERE kind = ? AND login = ?",
                                 (password, extra, kind, login))
                    conn.execute(
                        "UPDATE accounts SET status = 'free', order_id = NULL, sold_at = NULL "
                        "WHERE kind = ? AND login = ? AND status = 'sold' "
                        "AND (order_id IS NULL OR order_id = '' OR order_id = 'LOT_MISSING')",
                        (kind, login),
                    )
                    conn.execute(
                        "UPDATE account_history SET status = 'free', order_id = NULL, sold_at = NULL "
                        "WHERE login = ? AND status = 'sold' "
                        "AND (order_id IS NULL OR order_id = '' OR order_id = 'LOT_MISSING')",
                        (login,),
                    )
                    _history_upsert(conn, login, kind, "free")
                    continue
                hist = conn.execute(
                    "SELECT status, order_id FROM account_history WHERE login = ?", (login,)
                ).fetchone()
                if hist is not None and _is_really_sold_row(hist["status"], hist["order_id"]):
                    skipped_sold += 1
                    continue
                other = conn.execute(
                    "SELECT 1 FROM accounts WHERE login = ? LIMIT 1", (login,)
                ).fetchone()
                if other is not None:
                    continue
                conn.execute("INSERT INTO accounts(login, password, extra, kind, status, added_at) "
                             "VALUES (?, ?, ?, ?, 'free', ?)", (login, password, extra, kind, now))
                _history_upsert(conn, login, kind, "free")
                added += 1
            return added, removed
        finally:
            conn.close()


def clear_accounts(kind: str | None = None) -> int:
    """Удаляет аккаунты склада (все или только указанного kind)."""
    with _lock:
        conn = _connect()
        try:
            if kind:
                cur = conn.execute("DELETE FROM accounts WHERE kind = ?", (kind,))
            else:
                cur = conn.execute("DELETE FROM accounts")
            return cur.rowcount
        finally:
            conn.close()


def free_count(kind: str = "main") -> int:
    with _lock:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM accounts WHERE kind = ? AND status = 'free'", (kind,)
            ).fetchone()
            return int(row["c"])
        finally:
            conn.close()


def oldest_main_added_at() -> int:
    """Время добавления самого старого основного аккаунта (0, если склад пуст)."""
    with _lock:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT MIN(added_at) AS t FROM accounts WHERE kind = 'main'"
            ).fetchone()
            return int(row["t"]) if row and row["t"] else 0
        finally:
            conn.close()


def free_accounts(kind: str = "main", limit: int = 1000) -> list[dict]:
    """Свободные аккаунты склада в порядке добавления."""
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT * FROM accounts WHERE kind = ? AND status = 'free' ORDER BY id LIMIT ?",
                (kind, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def take_account(order_id: str, kind: str = "main") -> dict | None:
    """Атомарно берёт один свободный аккаунт и помечает проданным."""
    with _lock:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM accounts WHERE kind = ? AND status = 'free' ORDER BY id LIMIT 1",
                (kind,),
            ).fetchone()
            if row is None:
                conn.execute("ROLLBACK")
                return None
            sold_at = int(time.time())
            conn.execute(
                "UPDATE accounts SET status = 'sold', order_id = ?, sold_at = ? WHERE id = ?",
                (order_id, sold_at, row["id"]),
            )
            _history_upsert(conn, row["login"], row["kind"], "sold", str(order_id), sold_at)
            conn.execute("COMMIT")
            result = dict(row)
            result["status"] = "sold"
            result["order_id"] = order_id
            return result
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()


def mark_account_sold(account_id: int, order_id: str) -> bool:
    """Помечает конкретный свободный аккаунт проданным. True, если получилось."""
    with _lock:
        conn = _connect()
        try:
            sold_at = int(time.time())
            cur = conn.execute(
                "UPDATE accounts SET status = 'sold', order_id = ?, sold_at = ? "
                "WHERE id = ? AND status = 'free'",
                (str(order_id), sold_at, account_id),
            )
            if cur.rowcount > 0 and str(order_id) != "LOT_MISSING":
                row = conn.execute("SELECT login, kind FROM accounts WHERE id = ?", (account_id,)).fetchone()
                if row is not None:
                    _history_upsert(conn, row["login"], row["kind"], "sold", str(order_id), sold_at)
            return cur.rowcount > 0
        finally:
            conn.close()


def return_account(account_id: int) -> None:
    """Возвращает аккаунт на склад (например, если отправка сообщения не удалась)."""
    with _lock:
        conn = _connect()
        try:
            row = conn.execute("SELECT login, kind FROM accounts WHERE id = ?", (account_id,)).fetchone()
            conn.execute(
                "UPDATE accounts SET status = 'free', order_id = NULL, sold_at = NULL WHERE id = ?",
                (account_id,),
            )
            if row is not None:
                _history_upsert(conn, row["login"], row["kind"], "free")
        finally:
            conn.close()


def stats() -> dict:
    with _lock:
        conn = _connect()
        try:
            out = {}
            for kind in ("main", "bonus"):
                free = conn.execute(
                    "SELECT COUNT(*) AS c FROM accounts WHERE kind = ? AND status = 'free'", (kind,)
                ).fetchone()["c"]
                sold = conn.execute(
                    "SELECT COUNT(*) AS c FROM accounts WHERE kind = ? AND status = 'sold'", (kind,)
                ).fetchone()["c"]
                out[kind] = {"free": int(free), "sold": int(sold)}
            out["orders"] = int(conn.execute("SELECT COUNT(*) AS c FROM orders").fetchone()["c"])
            return out
        finally:
            conn.close()


# ===== заказы =====

def delivered_count(order_id: str) -> int:
    with _lock:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT delivered FROM orders WHERE order_id = ?", (str(order_id),)
            ).fetchone()
            return int(row["delivered"]) if row else 0
        finally:
            conn.close()


def get_order_row(order_id: str) -> dict | None:
    with _lock:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT * FROM orders WHERE order_id = ?", (str(order_id),)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def record_delivery(order_id: str, buyer: str, amount: int, price: float, delivered_now: int) -> None:
    now = int(time.time())
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO orders(order_id, buyer, amount, price, delivered, status, delivered_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'delivered', ?, ?) "
                "ON CONFLICT(order_id) DO UPDATE SET "
                "  buyer = excluded.buyer, "
                "  amount = excluded.amount, "
                "  price = excluded.price, "
                "  delivered = orders.delivered + excluded.delivered, "
                "  delivered_at = excluded.delivered_at",
                (str(order_id), buyer, int(amount), float(price), int(delivered_now), now, now),
            )
        finally:
            conn.close()


def try_claim_delivery(order_id: str, amount: int) -> int:
    """Атомарно резервирует остаток выдачи по заказу.

    Возвращает, сколько аккаунтов ещё можно выдать (0 — заказ уже выдан).
    Резерв сразу записывается в orders.delivered, поэтому даже два потока
    или два запуска не выдадут по заказу больше, чем оплачено.
    """
    amount = max(1, int(amount or 1))
    order_id = str(order_id)
    with _lock:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT delivered, amount FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            if row is None:
                need = amount
                conn.execute(
                    "INSERT INTO orders(order_id, amount, delivered, status, created_at, delivered_at) "
                    "VALUES (?, ?, ?, 'delivering', ?, ?)",
                    (order_id, amount, need, int(time.time()), int(time.time())),
                )
            else:
                already = int(row["delivered"] or 0)
                need = amount - already
                if need <= 0:
                    conn.execute("ROLLBACK")
                    return 0
                conn.execute(
                    "UPDATE orders SET amount = ?, delivered = ?, delivered_at = ? WHERE order_id = ?",
                    (amount, already + need, int(time.time()), order_id),
                )
            conn.execute("COMMIT")
            return need
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()


def release_delivery(order_id: str, count: int) -> None:
    """Возвращает резерв, если аккаунты не удалось выдать/отправить."""
    count = int(count or 0)
    if count <= 0:
        return
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE orders SET delivered = MAX(delivered - ?, 0), status = 'pending' WHERE order_id = ?",
                (count, str(order_id)),
            )
        finally:
            conn.close()


def mark_bonus_given(order_id: str, account_id: int) -> None:
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE orders SET bonus_given = 1, bonus_order_id = ? WHERE order_id = ?",
                (str(account_id), str(order_id)),
            )
        finally:
            conn.close()


def mark_order_processed(order_id: str, buyer: str, amount: int, price: float, delivered: int = 0) -> None:
    """Заводит заказ в базу без выдачи (старый/уже обработанный) — чтобы больше его не трогать."""
    now = int(time.time())
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO orders(order_id, buyer, amount, price, delivered, status, created_at, delivered_at) "
                "VALUES (?, ?, ?, ?, ?, 'delivered', ?, ?) "
                "ON CONFLICT(order_id) DO UPDATE SET "
                "  buyer = excluded.buyer, "
                "  amount = excluded.amount, "
                "  price = excluded.price, "
                "  delivered = MAX(orders.delivered, excluded.delivered)",
                (str(order_id), buyer, int(amount), float(price), int(delivered), now, now),
            )
        finally:
            conn.close()


def try_mark_bonus_given(order_id: str) -> bool:
    """Атомарно резервирует бонус за отзыв. True — бонус ещё не выдавался."""
    with _lock:
        conn = _connect()
        try:
            cur = conn.execute(
                "UPDATE orders SET bonus_given = 1 WHERE order_id = ? AND bonus_given = 0",
                (str(order_id),),
            )
            return cur.rowcount > 0
        finally:
            conn.close()


def unmark_bonus_given(order_id: str) -> None:
    """Снимает резерв бонуса, если отправить его не удалось."""
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE orders SET bonus_given = 0 WHERE order_id = ?",
                (str(order_id),),
            )
        finally:
            conn.close()


def delivered_orders_without_bonus() -> list[str]:
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT order_id FROM orders WHERE delivered > 0 AND bonus_given = 0"
            ).fetchall()
            return [r["order_id"] for r in rows]
        finally:
            conn.close()


def set_review_baseline(now: int | None = None) -> int:
    """Запоминает время запуска: отзывы/бонусы по старым заказам не трогаем."""
    value = int(now if now is not None else time.time())
    set_kv("review_baseline_at", str(value))
    return value


def review_baseline_at() -> int:
    return int(get_kv("review_baseline_at") or 0)


def delivered_orders(limit: int = 500) -> list[str]:
    """Все выданные заказы (новые первыми) — для проверки отзывов и ответов на них."""
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT order_id FROM orders WHERE delivered > 0 ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [r["order_id"] for r in rows]
        finally:
            conn.close()


# ===== kv =====

def get_kv(key: str, default: str | None = None) -> str | None:
    with _lock:
        conn = _connect()
        try:
            row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default
        finally:
            conn.close()


def set_kv(key: str, value: str) -> None:
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO kv(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )
        finally:
            conn.close()


# ===== GufeShop: цифровые лоты, отзывы и бонусы =====

def gshop_add_order(order_id: str, buyer: str, title: str, offer_id: str = "", price: float = 0) -> bool:
    """Регистрирует заказ GufeShop. True — если заказ новый."""
    now = int(time.time())
    with _lock:
        conn = _connect()
        try:
            cur = conn.execute(
                "INSERT OR IGNORE INTO gshop_orders(order_id, buyer, title, offer_id, price, created_at, delivered_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (str(order_id), buyer or "", title or "", str(offer_id or ""), float(price or 0), now, now),
            )
            return cur.rowcount > 0
        finally:
            conn.close()


def gshop_get_order(order_id: str) -> dict | None:
    with _lock:
        conn = _connect()
        try:
            row = conn.execute("SELECT * FROM gshop_orders WHERE order_id = ?", (str(order_id),)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def gshop_pending_reviews(limit: int = 200) -> list[dict]:
    """Заказы GufeShop, по которым ещё не обработан отзыв (ответ или бонус)."""
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT * FROM gshop_orders WHERE reply_sent = 0 OR bonus_sent = 0 "
                "ORDER BY created_at DESC LIMIT ?", (int(limit),)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def gshop_mark_reply(order_id: str) -> None:
    with _lock:
        conn = _connect()
        try:
            conn.execute("UPDATE gshop_orders SET reply_sent = 1 WHERE order_id = ?", (str(order_id),))
        finally:
            conn.close()


def gshop_mark_bonus(order_id: str, stars: int = 0, review_text: str = "") -> None:
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                "UPDATE gshop_orders SET bonus_sent = 1, review_stars = ?, review_text = ?, "
                "admin_reviewed = 1 WHERE order_id = ?",
                (int(stars or 0), review_text or "", str(order_id)),
            )
        finally:
            conn.close()


def gshop_list(limit: int = 500) -> list[dict]:
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT * FROM gshop_orders ORDER BY created_at DESC LIMIT ?", (int(limit),)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def gshop_stats() -> dict:
    with _lock:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS c, COALESCE(SUM(price), 0) AS s, "
                "COALESCE(SUM(bonus_sent), 0) AS b, COALESCE(SUM(reply_sent), 0) AS r "
                "FROM gshop_orders"
            ).fetchone()
            return {"orders": int(row["c"]), "sum": float(row["s"] or 0),
                    "bonuses": int(row["b"] or 0), "replies": int(row["r"] or 0)}
        finally:
            conn.close()
