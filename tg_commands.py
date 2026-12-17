"""Команды Telegram-бота: остатки склада и загрузка аккаунтов прямо из чата.

Команды (только для владельца — chat_id из TELEGRAM_CHAT_ID):
  /start, /help  — список команд
  /stats         — остатки склада
  /add           — загрузить основные аккаунты (для продажи в лоте)
  /bonus         — загрузить бонусные аккаунты (за отзыв)
  /cancel        — выйти из режима загрузки

Аккаунты можно прислать текстом (по строке login:password) или файлом .txt.
"""
from __future__ import annotations

import json
import logging
import threading
import urllib.request

import config
import db
import delivery
import notifier
from import_stock import parse_line

log = logging.getLogger("tg")

API_URL = "https://api.telegram.org/bot{token}/{method}"

HELP = (
    "🤖 Команды бота:\n"
    "/stats — остатки склада\n"
    "/add — загрузить основные аккаунты (для продажи)\n"
    "/bonus — загрузить бонусные аккаунты (за отзыв)\n"
    "/cancel — выйти из режима загрузки\n\n"
    "Как загрузить:\n"
    "1. Отправь /add (или /bonus)\n"
    "2. Пришли аккаунты: текстом (по строке login:password) "
    "или файлом .txt\n"
    "3. После загрузки удали своё сообщение с паролями из чата 🧹"
)

KIND_LABEL = {
    "main": "основные (для продажи)",
    "bonus": "бонусные (за отзыв)",
}


def _api(method: str, payload: dict | None = None, timeout: int = 40) -> dict:
    url = API_URL.format(token=config.TG_TOKEN, method=method)
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def parse_accounts(text: str) -> tuple[list[tuple[str, str, str]], int]:
    """Разбирает текст: по строке `login:password[:доп]`. Возвращает (строки, число непонятных)."""
    rows: list[tuple[str, str, str]] = []
    invalid = 0
    for line in text.splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#") or raw.startswith("/"):
            continue
        parsed = parse_line(raw)
        if parsed is None:
            invalid += 1
        else:
            rows.append(parsed)
    return rows, invalid


def _download_document(file_id: str) -> str:
    info = _api("getFile", {"file_id": file_id})
    if not info.get("ok"):
        raise RuntimeError(f"getFile: {info.get('description')}")
    path = info["result"]["file_path"]
    url = f"https://api.telegram.org/file/bot{config.TG_TOKEN}/{path}"
    with urllib.request.urlopen(url, timeout=90) as r:
        raw = r.read(20 * 1024 * 1024)
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1251", errors="ignore")


def _sync_lot(client) -> str:
    try:
        delivery.sync_lot(client)
        secrets = client.get_lot_secrets()
        return f"🔄 Лот обновлён: в автовыдаче FunPay {len(secrets)} акк."
    except Exception as exc:
        log.warning("Не удалось сразу обновить лот: %s", exc)
        return "🔄 Склад пополнен, лот обновится автоматически при следующем подъёме."


def process_accounts(client, kind: str, text: str) -> str:
    """Добавляет аккаунты на склад и возвращает ответ для Telegram."""
    rows, invalid = parse_accounts(text)
    if not rows:
        return (
            "❌ Не нашёл ни одного аккаунта.\n"
            "Формат: одна строка = login:password, например:\n"
            "mail@gmail.com:parol123"
        )
    before = db.free_count(kind)
    added = db.add_accounts(rows, kind=kind)
    after = db.free_count(kind)
    dup = len(rows) - added

    lines = [
        f"✅ Загружено ({KIND_LABEL.get(kind, kind)})",
        f"Принято строк: {len(rows)}",
        f"Новых добавлено: {added}",
    ]
    if dup:
        lines.append(f"Уже были в базе (пропущены): {dup}")
    if invalid:
        lines.append(f"Непонятных строк: {invalid}")
    lines.append(f"Свободно на складе: было {before}, стало {after}")
    if kind == "main" and added:
        lines.append(_sync_lot(client))
    lines.append(
        "\nМожно прислать ещё аккаунты или выйти из режима: /cancel\n"
        "🧹 Не забудь удалить своё сообщение с паролями из чата."
    )
    return "\n".join(lines)


def _stats_text() -> str:
    s = db.stats()
    return (
        "📦 Склад:\n"
        f"• Основные (продажа): свободно {s['main']['free']}, продано {s['main']['sold']}\n"
        f"• Бонусные (отзыв): свободно {s['bonus']['free']}, продано {s['bonus']['sold']}\n"
        f"• Заказов в базе: {s['orders']}\n"
        f"• Лот: {config.LOT_ID} — {config.LOT_PRICE:.2f}₽"
    )


def _get_wait() -> str:
    val = db.get_kv("tg_wait") or ""
    return val if val in ("main", "bonus") else ""


def _set_wait(kind: str) -> None:
    db.set_kv("tg_wait", kind)


def _handle_update(client, upd: dict) -> None:
    msg = upd.get("message") or {}
    chat_id = str((msg.get("chat") or {}).get("id") or "")
    if not chat_id or chat_id != str(config.TG_CHAT):
        return

    text = (msg.get("text") or msg.get("caption") or "").strip()
    doc = msg.get("document")
    wait = _get_wait()

    first_line = text.splitlines()[0].strip() if text else ""
    first_token = first_line.split()[0] if first_line else ""
    cmd = first_token.split("@")[0].lower() if first_token.startswith("/") else ""
    rest = text[len(first_token):].strip() if cmd else ""

    if cmd in ("/start", "/help"):
        _set_wait("")
        notifier.send(HELP)
        return

    if cmd == "/stats":
        notifier.send(_stats_text())
        return

    if cmd == "/cancel":
        _set_wait("")
        notifier.send("Ок, вышёл из режима загрузки. /help — список команд.")
        return

    if cmd in ("/add", "/bonus"):
        kind = "main" if cmd == "/add" else "bonus"
        if rest or doc:
            # команда и аккаунты пришли одним сообщением
            if doc:
                try:
                    content = _download_document(doc["file_id"])
                except Exception as exc:
                    notifier.send(f"❌ Не смог скачать файл: {exc}")
                    return
                notifier.send(process_accounts(client, kind, content))
            else:
                notifier.send(process_accounts(client, kind, rest))
            _set_wait(kind)
            return
        _set_wait(kind)
        kind_name = "основные (для продажи)" if kind == "main" else "бонусные (за отзыв)"
        notifier.send(
            f"Жду аккаунты: {kind_name}.\n"
            "Пришли текстом (по строке login:password) или файлом .txt.\n"
            "/cancel — отмена."
        )
        return

    # ждём аккаунты после /add или /bonus
    if wait:
        if doc:
            try:
                content = _download_document(doc["file_id"])
            except Exception as exc:
                notifier.send(f"❌ Не смог скачать файл: {exc}")
                return
            notifier.send(process_accounts(client, wait, content))
        elif text:
            notifier.send(process_accounts(client, wait, text))
        else:
            notifier.send("Пришли аккаунты текстом или файлом .txt (или /cancel).")
        return

    if doc:
        notifier.send("Сначала отправь /add (для продажи) или /bonus (за отзыв), потом файл.")
        return

    if text:
        notifier.send("Не понял команду. /help — список команд.")


def tg_loop(client, stop_event: threading.Event) -> None:
    """Слушает сообщения Telegram-бота и выполняет команды владельца."""
    if not (config.TG_TOKEN and config.TG_CHAT):
        log.info("Telegram-команды выключены (не заданы TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID)")
        return
    try:
        offset = int(db.get_kv("tg_offset") or 0)
    except ValueError:
        offset = 0
    log.info("Telegram-команды запущены (чат %s)", config.TG_CHAT)

    while not stop_event.is_set():
        try:
            data = _api(
                "getUpdates",
                {"offset": offset, "timeout": 20, "allowed_updates": ["message"]},
                timeout=35,
            )
            for upd in data.get("result", []):
                offset = upd["update_id"] + 1
                try:
                    _handle_update(client, upd)
                except Exception as exc:
                    log.exception("Ошибка команды из Telegram: %s", exc)
                    notifier.send(f"⚠️ Ошибка при обработке сообщения: {exc}")
                finally:
                    db.set_kv("tg_offset", str(offset))
        except Exception as exc:
            if stop_event.is_set():
                break
            log.warning("Опрос Telegram не удался: %s", exc)
            stop_event.wait(5)
