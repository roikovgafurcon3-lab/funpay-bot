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
import time
import urllib.request

import config
import db
import delivery
import gshop
import notifier
from import_stock import parse_line

log = logging.getLogger("tg")

API_URL = "https://api.telegram.org/bot{token}/{method}"

HELP = (
    "🤖 Команды админа (владелец):\n"
    "/stats — склад, GufeShop, выручка\n"
    "/stock — остатки и что заканчивается\n"
    "/lots — все лоты FunPay\n"
    "/lot <id> — инфо о лоте (id лота или № каталога)\n"
    "/edit <id> title|desc|price <текст> — изменить лот\n"
    "/addlot <№ каталога> [id-шаблона] — выставить новый лот\n"
    "/restock — пополнить автовыдачу всех цифровых лотов\n"
    "/raise — поднять лоты\n"
    "/sync — синхронизировать лоты с каталогом\n"
    "/pause — снять все лоты GufeShop с продажи\n"
    "/resume — вернуть лоты GufeShop в продажу\n"
    "/report — отчёт за сутки\n"
    "/add — загрузить основные аккаунты (для продажи)\n"
    "/bonus — загрузить бонусные аккаунты (за отзыв)\n"
    "/check — проверить файл аккаунтов (ничего не добавляет)\n"
    "/checkbonus — проверить файл бонусных аккаунтов\n"
    "/cancel — выйти из режима загрузки\n\n"
    "Аккаунты: /add или /bonus → текст login:password или файл .txt.\n"
    "После загрузки удали своё сообщение с паролями 🧹"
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


def _sold_block(sold: list[str], limit: int = 80) -> list[str]:
    if not sold:
        return []
    lines = [f"Список уже проданных ({len(sold)}):"]
    for login in sold[:limit]:
        lines.append(f"• {login}")
    if len(sold) > limit:
        lines.append(f"… и ещё {len(sold) - limit}")
    return lines


def process_accounts(client, kind: str, text: str) -> str:
    """Добавляет аккаунты на склад и возвращает ответ для Telegram."""
    rows, invalid = parse_accounts(text)
    if not rows:
        return (
            "❌ Не нашёл ни одного аккаунта.\n"
            "Формат: одна строка = login:password, например:\n"
            "mail@gmail.com:parol123"
        )
    report = db.check_accounts(rows, kind=kind)
    before = db.free_count(kind)
    added = db.add_accounts(rows, kind=kind)
    after = db.free_count(kind)

    lines = [
        f"✅ Загружено ({KIND_LABEL.get(kind, kind)})",
        f"Принято строк: {len(rows)}",
        f"Новых добавлено: {added}",
    ]
    if report["existing"]:
        lines.append(f"Уже есть на складе (пропущены): {len(report['existing'])}")
    lines += _sold_block(report["sold"])
    if report["duplicates"]:
        lines.append(f"Дубликаты внутри файла: {len(report['duplicates'])}")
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


def check_accounts_report(kind: str, text: str) -> str:
    """Проверяет список аккаунтов без записи на склад."""
    rows, invalid = parse_accounts(text)
    if not rows:
        return ("❌ Не нашёл ни одного аккаунта.\n"
                "Формат: одна строка = login:password.")
    report = db.check_accounts(rows, kind=kind)
    lines = [
        f"🔍 Проверка ({KIND_LABEL.get(kind, kind)}) — ничего не добавляю",
        f"Принято строк: {len(rows)}",
        f"Новых: {len(report['new'])}",
        f"Уже на складе: {len(report['existing'])}",
        f"Уже проданы ранее: {len(report['sold'])}",
    ]
    lines += _sold_block(report["sold"])
    if report["duplicates"]:
        lines.append(f"Дубликаты внутри файла: {len(report['duplicates'])}")
    if invalid:
        lines.append(f"Непонятных строк: {invalid}")
    lines.append("\nМожно прислать ещё файл на проверку или /cancel.")
    return "\n".join(lines)


def _stats_text() -> str:
    s = db.stats()
    return (
        "📦 Склад CPM:\n"
        f"• Основные (продажа): свободно {s['main']['free']}, продано {s['main']['sold']}\n"
        f"• Бонусные (отзыв): свободно {s['bonus']['free']}, продано {s['bonus']['sold']}\n"
        f"• Заказов в базе: {s['orders']}\n"
        f"• Лот: {config.LOT_ID} — {config.LOT_PRICE:.2f}₽\n\n"
        + gshop.stock_lines()
    )


def _resolve_lot_id(arg: str):
    """ID лота FunPay по номеру лота или ID каталога."""
    arg = arg.strip().lstrip("#")
    if arg.isdigit() and len(arg) >= 7:
        return arg
    item = gshop.find_item(arg)
    if item and item.get("funpay_offer_id"):
        return str(item["funpay_offer_id"])
    return arg


def _cmd_lots(client) -> str:
    try:
        lots = client.get_my_lots()
    except Exception as exc:
        return f"⚠️ Не удалось получить лоты: {exc}"
    if not lots:
        return "Лотов нет (или dry-run)."
    lines = [f"🏷 Лоты FunPay ({len(lots)}):"]
    for lot in lots[:40]:
        lines.append(f"• {lot['id']} — {lot['title'][:55]} — {lot['price']:.2f}₽")
    if len(lots) > 40:
        lines.append(f"…и ещё {len(lots) - 40}. /lot <id> — подробнее.")
    return "\n".join(lines)


def _cmd_lot(client, arg: str) -> str:
    if not arg:
        return "Использование: /lot <id лота или № каталога>"
    lot_id = _resolve_lot_id(arg)
    try:
        d = client.get_lot_dict(lot_id)
    except Exception as exc:
        return f"⚠️ Лот {lot_id}: ошибка: {exc}"
    item = gshop.find_item(arg) or gshop.find_item(lot_id)
    lines = [
        f"🏷 Лот {lot_id}",
        f"Название: {d.get('title')}",
        f"Цена: {d.get('price')}₽ | Наличие: {d.get('amount')} | Активен: {d.get('active')}",
        f"Автовыдача: {'вкл' if d.get('auto_delivery') else 'выкл'} | secrets: {len(d.get('secrets') or [])}",
        f"Описание: {len(d.get('description') or '')} симв.",
    ]
    if item:
        lines.append(f"Каталог: #{item.get('id')} — {item.get('title')}")
    return "\n".join(lines)


def _cmd_edit(client, rest: str) -> str:
    parts = rest.split(None, 2)
    if len(parts) < 3:
        return "Формат: /edit <id> title|desc|price <значение>"
    lot_id = _resolve_lot_id(parts[0])
    field = parts[1].lower()
    value = parts[2].strip()
    kwargs = {}
    if field in ("title", "название", "name"):
        kwargs["title"] = value
    elif field in ("desc", "description", "описание"):
        kwargs["description"] = value
    elif field in ("price", "цена"):
        try:
            kwargs["price"] = float(value.replace(",", "."))
        except ValueError:
            return "❌ Цена должна быть числом"
    else:
        return "Поле: title | desc | price"
    try:
        client.save_lot_dict(lot_id, **kwargs)
    except Exception as exc:
        return f"⚠️ Не удалось сохранить лот {lot_id}: {exc}"
    return f"✅ Лот {lot_id} обновлён ({field})."


def _cmd_addlot(client, rest: str) -> str:
    parts = rest.split()
    if not parts:
        return "Формат: /addlot <№ каталога> [id-шаблона]"
    item = gshop.find_item(parts[0])
    if not item:
        return f"❌ Товар {parts[0]} не найден в каталоге"
    template_id = parts[1] if len(parts) > 1 else ""
    try:
        msg = gshop.create_lot_from_catalog(client, item, template_id)
    except Exception as exc:
        return f"⚠️ Не удалось создать лот: {exc}"
    notifier.send(msg)
    return msg


def _cmd_restock_info(client) -> str:
    lines = [_stats_text(), "", "⚠️ Что заканчивается:"]
    s = db.stats()
    if s["main"]["free"] < 10:
        lines.append(f"• Основные аккаунты: осталось {s['main']['free']} — закинь /add")
    if s["bonus"]["free"] < 10:
        lines.append(f"• Бонусные аккаунты: осталось {s['bonus']['free']} — закинь /bonus")
    links = gshop.load_links()
    no_link = [x for x in gshop.gshop_lots() if not links.get(str(x.get("funpay_offer_id")))]
    if no_link:
        lines.append(f"• Цифровые лоты без ссылки: {len(no_link)}")
    if len(lines) == 3:
        lines.append("• Всё в наличии ✅")
    return "\n".join(lines)


def _cmd_restock(client) -> str:
    parts = []
    try:
        parts.append(gshop.restock_all(client))
    except Exception as exc:
        parts.append(f"GufeShop restock: ошибка — {exc}")
    try:
        delivery.sync_lot(client)
        parts.append("CPM-лот синхронизирован")
    except Exception as exc:
        parts.append(f"CPM sync: ошибка — {exc}")
    try:
        parts.append("Склад: " + gshop.auto_import_stock())
    except Exception as exc:
        parts.append(f"Автоимпорт: {exc}")
    return "\n".join(parts)


def _cmd_raise(client) -> str:
    groups = scheduler_groups(client)
    ok = 0
    waits = 0
    fails = 0
    for cid, sid, name in groups:
        try:
            res, wait = client.raise_lots_group(cid, sid)
        except Exception:
            res, wait = False, 0
        if res:
            ok += 1
        elif wait:
            waits += 1
        else:
            fails += 1
    return f"📈 Поднятие лотов: успешно {ok}, с паузой {waits}, ошибок {fails} (групп {len(groups)})."


def scheduler_groups(client):
    try:
        import scheduler
        return scheduler._get_groups(client)
    except Exception:
        return []


def _cmd_pause_resume(client, active: bool) -> str:
    items = gshop.gshop_lots()
    done = 0
    errors = 0
    for item in items:
        oid = item.get("funpay_offer_id")
        if not oid:
            continue
        try:
            client.save_lot_dict(oid, active=active)
            done += 1
        except Exception:
            errors += 1
        time.sleep(0.25)
    state = "возвращены в продажу" if active else "сняты с продажи"
    return f"⏸/▶️ Лоты GufeShop {state}: {done}, ошибок {errors}."


def _cmd_report() -> str:
    gs = db.gshop_stats()
    rows = db.gshop_list(200)
    day = int(time.time()) - 86400
    today = [r for r in rows if int(r.get("created_at") or 0) >= day]
    s = db.stats()
    lines = [
        "📊 Отчёт за сутки",
        f"• GufeShop: заказов за сутки {len(today)} на {sum(float(r.get('price') or 0) for r in today):.2f}₽",
        f"• GufeShop всего: заказов {gs['orders']} на {gs['sum']:.2f}₽, бонусов {gs['bonuses']}, ответов {gs['replies']}",
        f"• CPM склад: основных {s['main']['free']} (продано {s['main']['sold']}), бонусных {s['bonus']['free']} (продано {s['bonus']['sold']})",
        f"• Лотов GufeShop в каталоге: {len(gshop.gshop_lots())}",
    ]
    if today:
        lines.append("\nПоследние заказы GufeShop:")
        for r in today[:10]:
            lines.append(f"• #{r['order_id']} {r.get('buyer')} — {r.get('title','')[:40]} — {float(r.get('price') or 0):.2f}₽")
    return "\n".join(lines)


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

    if cmd == "/stock":
        notifier.send(_cmd_restock_info(client))
        return

    if cmd == "/lots":
        notifier.send(_cmd_lots(client))
        return

    if cmd == "/lot":
        notifier.send(_cmd_lot(client, rest))
        return

    if cmd == "/edit":
        notifier.send(_cmd_edit(client, rest))
        return

    if cmd == "/addlot":
        notifier.send(_cmd_addlot(client, rest))
        return

    if cmd == "/restock":
        notifier.send(_cmd_restock(client))
        return

    if cmd == "/raise":
        notifier.send(_cmd_raise(client))
        return

    if cmd == "/sync":
        try:
            parts = [gshop.sync_batch(client, limit=25)]
        except Exception as exc:
            parts = [f"GufeShop sync: ошибка — {exc}"]
        try:
            delivery.sync_lot(client)
            parts.append("CPM-лот синхронизирован")
        except Exception as exc:
            parts.append(f"CPM sync: ошибка — {exc}")
        notifier.send("\n".join(parts))
        return

    if cmd == "/pause":
        notifier.send(_cmd_pause_resume(client, False))
        return

    if cmd == "/resume":
        notifier.send(_cmd_pause_resume(client, True))
        return

    if cmd == "/report":
        notifier.send(_cmd_report())
        return

    if cmd == "/cancel":
        _set_wait("")
        notifier.send("Ок, вышёл из режима загрузки. /help — список команд.")
        return

    if cmd in ("/check", "/checkbonus"):
        kind = "main" if cmd == "/check" else "bonus"
        mode = "check_" + kind
        if rest or doc:
            if doc:
                try:
                    content = _download_document(doc["file_id"])
                except Exception as exc:
                    notifier.send(f"❌ Не смог скачать файл: {exc}")
                    return
                notifier.send(check_accounts_report(kind, content))
            else:
                notifier.send(check_accounts_report(kind, rest))
            _set_wait(mode)
            return
        _set_wait(mode)
        notifier.send("🔍 Жду файл или текст логинов для проверки (ничего не добавляю).\n/cancel — отмена.")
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
            if wait in ("check_main", "check_bonus"):
                notifier.send(check_accounts_report(wait.split("_", 1)[1], content))
            else:
                notifier.send(process_accounts(client, wait, content))
        elif text:
            if wait in ("check_main", "check_bonus"):
                notifier.send(check_accounts_report(wait.split("_", 1)[1], text))
            else:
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
