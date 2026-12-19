"""Выдача аккаунтов покупателю и бонус за отзыв.

Два режима (DELIVERY_MODE в .env):
  funpay_auto — используется встроенная автовыдача FunPay: бот держит список
                "секретов" лота в актуальном состоянии, а покупателю отправляет
                только инструкцию. Самый надёжный вариант.
  chat        — бот сам присылает логин/пароль в чат (автовыдача FunPay выключается).
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone

import config
import db
import notifier
import gshop

log = logging.getLogger("delivery")
_delivery_lock = threading.RLock()

NY_TEXT = (
    "⁡⁡⁡🌲 Поздравляю Вас с наступающим Новым Годом! 🌲\n\n"
    "🌟 Помогите мне осуществить мою новогоднюю мечту и набрать 500 отзывов до конца года!\n"
    "🙏 Заранее благодарю за Ваше время и поддержку!"
)


def is_cpm_title(title: str) -> bool:
    t = " ".join(str(title or "").split()).lower()
    if not t:
        return True  # старые события без названия — считаем CPM
    if gshop.find_item_by_title(title) is not None:
        return False
    if "вся машина" in t or "car parking" in t or "cpm" in t:
        return True
    try:
        lot = " ".join(str(config.LOT_TITLE).split()).lower()
        if t == lot or t.startswith(lot[:30]):
            return True
    except Exception:
        pass
    return False


def _order_epoch(ev) -> float | None:
    """Дата заказа FunPay (МСК) -> unix-время. None, если дата не распознана."""
    raw = getattr(ev, "date", "") or ""
    if isinstance(raw, datetime):
        dt = raw if raw.tzinfo else raw.replace(tzinfo=timezone(timedelta(hours=3)))
        return dt.timestamp()
    raw = str(raw).strip()
    if not raw:
        return None
    try:
        dt = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone(timedelta(hours=3))
        )
        return dt.timestamp()
    except ValueError:
        return None


def _render(filename: str, ctx: dict) -> str:
    """Подставляет {login}, {password} и т.д. в текстовый шаблон (без .format — безопасно к скобкам)."""
    text = (config.BASE_DIR / filename).read_text(encoding="utf-8").strip()
    for key, value in ctx.items():
        text = text.replace("{" + key + "}", str(value))
    text = text.replace("{extra_line}", f"📝 Доп.: {ctx['extra']}\n" if ctx.get("extra") else "")
    return text


def _buyer_text(acc: dict) -> dict:
    return {
        "login": acc["login"],
        "password": acc["password"],
        "extra": acc.get("extra") or "",
    }


def import_lot_secrets(client) -> int:
    """Переносит аккаунты, уже лежащие в лоте (встроенная автовыдача), на склад бота."""
    if config.DELIVERY_MODE != "funpay_auto" or not config.LOT_ID:
        return 0
    try:
        secrets = client.get_lot_secrets()
    except Exception as exc:
        log.warning("Не удалось прочитать секреты лота: %s", exc)
        return 0
    rows = []
    for line in secrets:
        login, sep, password = line.partition(":")
        if sep and login.strip() and password.strip():
            rows.append((login.strip(), password.strip(), ""))
    added = db.add_accounts(rows, kind="main") if rows else 0
    if added:
        log.info("Из лота на склад добавлено аккаунтов: %s", added)
    return added


def sync_lot(client) -> None:
    """Приводит лот в соответствие со складом: количество, секреты, цена, описание."""
    if not (config.AUTO_UPDATE_LOT and config.LOT_ID):
        return
    try:
        if config.DELIVERY_MODE == "funpay_auto":
            accounts = db.free_accounts("main", limit=config.LOT_AMOUNT_MAX)
            secrets = [f"{a['login']}:{a['password']}" for a in accounts]
            client.update_lot(len(secrets), secrets=secrets)
            log.info("Лот обновлён: %s аккаунтов в автовыдаче", len(secrets))
        else:
            free = min(db.free_count("main"), config.LOT_AMOUNT_MAX)
            client.update_lot(free, secrets=[])
            log.info("Лот обновлён: количество %s, автовыдача FunPay выключена", free)
    except Exception as exc:
        log.warning("Не удалось обновить лот: %s", exc)


def deliver_order(client, order_id: str, buyer: str, amount: int, price: float) -> int:
    """Обрабатывает оплаченный заказ. Возвращает число выданных аккаунтов."""
    order_id = str(order_id)
    amount = max(1, int(amount or 1))
    if db.gshop_get_order(order_id):
        log.info("Заказ #%s относится к GufeShop — CPM-выдача не нужна", order_id)
        return 0
    with _delivery_lock:
        # Атомарный резерв: заказ резервируется один раз, повторный вызов вернёт 0
        need = db.try_claim_delivery(order_id, amount)
        if need <= 0:
            log.info("Заказ #%s уже выдан, пропускаю", order_id)
            return 0
        already = amount - need
        try:
            if config.DELIVERY_MODE == "funpay_auto":
                return _deliver_auto(client, order_id, buyer, amount, need, already, price)
            return _deliver_chat(client, order_id, buyer, amount, need, already, price)
        except Exception:
            db.release_delivery(order_id, need)
            raise


def reconcile_orders(client) -> int:
    """Сверка заказов FunPay со складом (режим funpay_auto).

    Подхватывает оплаченные заказы, которые бот пропустил (пока не работал,
    потерял событие, переподключился), отмечает проданные аккаунты и шлёт
    инструкцию покупателю. Старые заказы до этой базы просто учитываются,
    без списания аккаунтов со склада и без сообщений покупателю.
    """
    if config.DELIVERY_MODE != "funpay_auto" or not config.LOT_ID:
        return 0
    with _delivery_lock:
        try:
            orders = [ev for ev in client.recent_orders() if is_cpm_title(getattr(ev, "title", ""))]
            lot_secrets = set(client.get_lot_secrets())
        except Exception as exc:
            log.warning("Сверка заказов: не удалось получить данные FunPay: %s", exc)
            return 0

        # Первый запуск с новой базой: запоминаем все текущие заказы как старые
        if not db.get_kv("orders_initialized"):
            for ev in orders:
                if db.get_order_row(ev.order_id) is None:
                    db.mark_order_processed(ev.order_id, ev.buyer, ev.amount, ev.price, ev.amount)
                db.set_kv(f"bonus_blocked:{ev.order_id}", "1")
            db.set_kv("orders_initialized", "1")
            if not db.review_baseline_at():
                db.set_review_baseline()
            log.info("Сверка: первый запуск, зафиксировано старых заказов: %s", len(orders))
            return 0

        oldest_added = db.oldest_main_added_at()
        missing = {
            a["id"]: a
            for a in db.free_accounts("main", limit=100000)
            if f"{a['login']}:{a['password']}" not in lot_secrets
        }

        pending = [ev for ev in orders if db.delivered_count(ev.order_id) < ev.amount]
        pending.sort(key=lambda e: (getattr(e, "date", "") or ""), reverse=True)

        recovered = []
        changed = False
        for ev in pending:
            already = db.delivered_count(ev.order_id)
            need = ev.amount - already
            if need <= 0:
                continue
            epoch = _order_epoch(ev)
            is_recent = epoch is None or oldest_added <= 0 or epoch >= oldest_added
            status = (getattr(ev, "status", "") or "").upper()

            if not is_recent:
                # Старый заказ (до текущей базы): учитываем, но склад и покупателя не трогаем
                db.mark_order_processed(ev.order_id, ev.buyer, ev.amount, ev.price, ev.amount)
                db.set_kv(f"bonus_blocked:{ev.order_id}", "1")
                continue

            # Зарезервировать остаток выдачи (0 — уже обработано другим потоком/запуском)
            claim = db.try_claim_delivery(ev.order_id, ev.amount)
            if claim <= 0:
                continue
            matched = 0
            for acc_id in list(missing.keys()):
                if matched >= claim:
                    break
                if db.mark_account_sold(acc_id, ev.order_id):
                    missing.pop(acc_id, None)
                    matched += 1

            taken = 0
            if matched < claim:
                for _ in range(claim - matched):
                    acc = db.take_account(ev.order_id, kind="main")
                    if acc is None:
                        break
                    taken += 1

            stock_marked = matched + taken
            if stock_marked < claim:
                db.release_delivery(ev.order_id, claim - stock_marked)
            if stock_marked <= 0:
                continue
            changed = True
            recovered.append((ev, stock_marked, stock_marked))

            # Инструкцию отправляем только по свежему оплаченному заказу, который ещё не обрабатывали
            if status == "PAID" and already == 0 and not db.get_kv(f"auto_msg_sent:{ev.order_id}"):
                ctx = {
                    "order_id": ev.order_id,
                    "buyer": ev.buyer,
                    "login": "",
                    "password": "",
                    "extra": "",
                    "product": config.LOT_TITLE,
                }
                try:
                    if client.send_to_buyer(ev.buyer, _render(config.AUTO_MSG_FILE, ctx)):
                        db.set_kv(f"auto_msg_sent:{ev.order_id}", "1")
                except Exception as exc:
                    log.warning("Сверка: не удалось отправить инструкцию %s: %s", ev.buyer, exc)

        # Аккаунты, которые пропали из лота FunPay, но не привязались к заказу
        # (возврат, ручное удаление, сбой): НЕ возвращаем их в лот, иначе будет повторная выдача.
        # Только если лот реально непустой (иначе возможен сбой чтения секретов).
        if lot_secrets:
            for acc_id in list(missing.keys()):
                if db.mark_account_sold(acc_id, "LOT_MISSING"):
                    missing.pop(acc_id, None)
                    changed = True
                    log.warning(
                        "Сверка: аккаунт id=%s пропал из лота без заказа — помечен проданным (не вернём в лот)",
                        acc_id,
                    )

        if recovered:
            log.info(
                "Сверка заказов: учтено %s (последние: %s)",
                len(recovered),
                ", ".join(
                    f"#{ev.order_id} {ev.buyer} {record_now}шт {ev.price:.2f}₽ {ev.status}"
                    for ev, record_now, _ in recovered[:5]
                ),
            )
            lines = [f"🔄 Сверка заказов: учтено {len(recovered)}"]
            for ev, record_now, _ in recovered[:5]:
                lines.append(
                    f"• #{ev.order_id} {ev.buyer} — {record_now} шт. "
                    f"({ev.price:.2f}₽, {ev.status})"
                )
            notifier.send("\n".join(lines))
        if changed:
            sync_lot(client)
        return len(recovered)


def _deliver_auto(client, order_id, buyer, amount, need, already, price) -> int:
    """FunPay уже отправил аккаунт сам — отмечаем проданные и шлём инструкцию."""
    sent = 0
    try:
        lot_secrets = set(client.get_lot_secrets())
    except Exception as exc:
        log.warning("Не удалось прочитать секреты лота: %s", exc)
        lot_secrets = None

    # Какие из свободных аккаунтов FunPay уже забрал из лота (их нет в secrets)
    if lot_secrets is not None:
        for acc in db.free_accounts("main", limit=100000):
            if sent >= need:
                break
            secret = f"{acc['login']}:{acc['password']}"
            if secret not in lot_secrets and db.mark_account_sold(acc["id"], order_id):
                sent += 1

    # Если FunPay ещё не успел убрать секрет из лота — берём по порядку
    while sent < need:
        acc = db.take_account(order_id, kind="main")
        if acc is None:
            break
        sent += 1

    if sent < need:
        db.release_delivery(order_id, need - sent)

    if sent:
        ctx = {
            "order_id": order_id,
            "buyer": buyer,
            "login": "",
            "password": "",
            "extra": "",
            "product": config.LOT_TITLE,
        }
        if not db.get_kv(f"auto_msg_sent:{order_id}"):
            try:
                if client.send_to_buyer(buyer, _render(config.AUTO_MSG_FILE, ctx)):
                    db.set_kv(f"auto_msg_sent:{order_id}", "1")
            except Exception as exc:
                log.warning("Не удалось отправить инструкцию покупателю %s: %s", buyer, exc)

    free_left = db.free_count("main")
    if sent < need:
        left = need - sent
        log.error("Заказ #%s: не хватило %s акк. (осталось %s)", order_id, left, free_left)
        notifier.send(
            f"⚠️ Заказ #{order_id} ({buyer}): выдано {already + sent}/{amount}. "
            f"Не хватило {left}! Осталось на складе: {free_left}."
        )
        try:
            client.send_to_buyer(
                buyer,
                f"✅ Выдал {already + sent} из {amount} аккаунтов. "
                f"Остальные {left} пришлю в ближайшее время — пополняю склад.",
            )
        except Exception as exc:
            log.warning("Не удалось предупредить покупателя %s: %s", buyer, exc)
    else:
        log.info("Заказ #%s (%s): отмечено %s акк. (автовыдача FunPay)", order_id, buyer, sent)
        notifier.send(
            f"✅ Заказ #{order_id} ({buyer}) — {sent} акк. ({price:.2f}₽). "
            f"Осталось на складе: {free_left}."
        )

    sync_lot(client)
    return sent


def _deliver_chat(client, order_id, buyer, amount, need, already, price) -> int:
    """Бот сам отправляет логин/пароль в чат."""
    sent = 0
    for _ in range(need):
        acc = db.take_account(order_id, kind="main")
        if acc is None:
            break
        text = _render(config.DELIVERY_TEXT_FILE, {**_buyer_text(acc), "order_id": order_id, "buyer": buyer})
        try:
            ok = client.send_to_buyer(buyer, text)
        except Exception as exc:
            log.exception("Ошибка отправки по заказу #%s: %s", order_id, exc)
            ok = False
        if not ok:
            db.return_account(acc["id"])
            break
        sent += 1

    if sent < need:
        db.release_delivery(order_id, need - sent)

    free_left = db.free_count("main")
    if sent < need:
        left = need - sent
        log.error("Заказ #%s: выдано %s из %s (осталось %s)", order_id, sent, amount, free_left)
        notifier.send(
            f"⚠️ Заказ #{order_id} ({buyer}): выдано {already + sent}/{amount}. "
            f"Не хватило {left} акк.! Пополните склад (осталось {free_left})."
        )
        try:
            client.send_to_buyer(
                buyer,
                f"✅ Выдал {already + sent} из {amount} аккаунтов. "
                f"Остальные {left} пришлю в ближайшее время — пополняю склад. Спасибо за понимание!",
            )
        except Exception as exc:
            log.warning("Не удалось предупредить покупателя %s: %s", buyer, exc)
    else:
        log.info("Заказ #%s (%s): выдано %s акк.", order_id, buyer, sent)
        notifier.send(
            f"✅ Заказ #{order_id} ({buyer}) — выдано {sent} акк. "
            f"({price:.2f}₽). На складе осталось: {free_left}."
        )

    if config.SYNC_LOT_ON_DELIVERY:
        sync_lot(client)

    return sent


def reply_to_review(client, order_id: str, info: dict | None = None) -> bool:
    """Оставляет «Ответ продавца» под отзывом покупателя (один раз на заказ)."""
    if not config.REVIEW_REPLY_ENABLED:
        return False
    order_id = str(order_id)
    if db.get_kv(f"review_reply:{order_id}"):
        return False
    if info is None:
        row = db.get_order_row(order_id)
        if row is None or not row["delivered"]:
            return False
        try:
            info = client.order_info(order_id)
        except Exception as exc:
            log.warning("Не удалось получить заказ #%s: %s", order_id, exc)
            return False
    if not info.get("has_review"):
        return False
    if info.get("review_reply"):
        # ответ уже стоит (например, оставлен вручную) — помечаем и не дублируем
        db.set_kv(f"review_reply:{order_id}", "1")
        return False

    text = _render(
        config.REVIEW_REPLY_FILE,
        {"order_id": order_id, "buyer": info.get("buyer") or "",
         "product": config.LOT_TITLE, "review_text": info.get("review_text") or ""},
    )
    try:
        ok = client.reply_review(order_id, text)
    except Exception as exc:
        log.exception("Не удалось ответить на отзыв по заказу #%s: %s", order_id, exc)
        ok = False

    if ok:
        db.set_kv(f"review_reply:{order_id}", "1")
        log.info("Заказ #%s: ответ продавца на отзыв опубликован (%s★)", order_id, info.get("review_stars"))
        notifier.send(
            f"💬 Заказ #{order_id} ({info.get('buyer')}): отзыв {info.get('review_stars')}★, ответ отправлен."
        )
    return ok


def _give_bonus(client, order_id: str, info: dict) -> bool:
    """Выдаёт бонусный аккаунт в чат, если отзыв подходит под условия."""
    order_id = str(order_id)
    stars = info.get("review_stars") or 0
    if config.BONUS_MIN_STARS and stars < config.BONUS_MIN_STARS:
        log.info("Заказ #%s: отзыв на %s★, бонус только от %s★", order_id, stars, config.BONUS_MIN_STARS)
        return False

    # Бонус только один раз на заказ и только за заказ, созданный после запуска
    if not _order_is_bonus_eligible(order_id):
        log.info("Заказ #%s: старый заказ (до запуска) — бонус не выдаём", order_id)
        return False
    if not db.try_mark_bonus_given(order_id):
        log.info("Заказ #%s: бонус уже выдавался, пропускаю", order_id)
        return False

    acc = db.take_account(order_id, kind="bonus")
    if acc is None:
        db.unmark_bonus_given(order_id)
        log.error("Заказ #%s: есть отзыв, но на складе НЕТ бонусных аккаунтов", order_id)
        notifier.send(
            f"⚠️ Заказ #{order_id} ({info.get('buyer')}): отзыв есть, но закончились БОНУСНЫЕ аккаунты!"
        )
        return False

    text = _render(
        config.BONUS_TEXT_FILE,
        {**_buyer_text(acc), "order_id": order_id, "buyer": info.get("buyer") or "",
         "product": config.LOT_TITLE, "review_text": info.get("review_text") or "",
         "review_stars": info.get("review_stars") or ""},
    )
    try:
        ok = client.send_to_buyer(info["buyer"], text)
    except Exception as exc:
        log.exception("Не удалось отправить бонус по заказу #%s: %s", order_id, exc)
        ok = False

    if not ok:
        db.return_account(acc["id"])
        db.unmark_bonus_given(order_id)
        return False

    db.mark_bonus_given(order_id, acc["id"])
    log.info("Заказ #%s: бонус выдан (%s★)", order_id, stars)
    notifier.send(f"🎁 Заказ #{order_id} ({info.get('buyer')}): отзыв {stars}★, бонус выдан.")
    return True


def _order_is_bonus_eligible(order_id: str) -> bool:
    """Бонус положен только за заказ, созданный после запуска (baseline)."""
    order_id = str(order_id)
    if db.get_kv(f"bonus_blocked:{order_id}"):
        return False
    row = db.get_order_row(order_id)
    if row is None:
        return False
    baseline = db.review_baseline_at()
    if baseline <= 0:
        baseline = db.set_review_baseline()
        return False
    return int(row.get("created_at") or 0) >= baseline


def process_review(client, order_id: str) -> None:
    """Реакция на отзыв: «Ответ продавца» + бонусный аккаунт в чат."""
    order_id = str(order_id)
    if db.gshop_get_order(order_id):
        return
    row = db.get_order_row(order_id)
    if row is None or not row["delivered"]:
        return
    if db.get_kv(f"bonus_blocked:{order_id}") and db.get_kv(f"review_reply:{order_id}"):
        return
    need_reply = config.REVIEW_REPLY_ENABLED and not db.get_kv(f"review_reply:{order_id}")
    need_bonus = (
        config.BONUS_ENABLED
        and not row["bonus_given"]
        and not db.get_kv(f"bonus_blocked:{order_id}")
        and _order_is_bonus_eligible(order_id)
    )
    if not (need_reply or need_bonus):
        return

    try:
        info = client.order_info(order_id)
    except Exception as exc:
        log.warning("Не удалось получить заказ #%s: %s", order_id, exc)
        return
    if not info.get("has_review"):
        return

    if need_reply:
        reply_to_review(client, order_id, info)
    if need_bonus:
        _give_bonus(client, order_id, info)


def try_give_bonus(client, order_id: str) -> bool:
    """Совместимость: обрабатывает отзыв (ответ + бонус), возвращает True, если бонус выдан."""
    order_id = str(order_id)
    row = db.get_order_row(order_id)
    if row is None or not row["delivered"] or row["bonus_given"]:
        return False
    if db.get_kv(f"bonus_blocked:{order_id}"):
        return False
    if not config.BONUS_ENABLED:
        process_review(client, order_id)
        return False
    process_review(client, order_id)
    row = db.get_order_row(order_id)
    return bool(row and row["bonus_given"])


def send_new_year_prompt(client, order_id: str, info: dict | None = None) -> bool:
    """После подтверждения заказа (CLOSED) и до отзыва — шлёт новогоднее сообщение один раз."""
    order_id = str(order_id)
    if db.get_kv(f"ny_sent:{order_id}"):
        return False
    if db.gshop_get_order(order_id):
        return False  # GufeShop обрабатывается в gshop.process_reviews
    row = db.get_order_row(order_id)
    if row is None or not row["delivered"]:
        return False
    if info is None:
        try:
            info = client.order_info(order_id)
        except Exception:
            return False
    status = (info.get("status") or "").upper()
    if status != "CLOSED" or info.get("has_review"):
        return False
    try:
        ok = client.send_to_buyer(info.get("buyer") or row.get("buyer") or "", NY_TEXT)
    except Exception as exc:
        log.warning("Новогоднее сообщение #%s: %s", order_id, exc)
        ok = False
    if ok:
        db.set_kv(f"ny_sent:{order_id}", "1")
        log.info("Заказ #%s: отправлено новогоднее сообщение (просьба оставить отзыв)", order_id)
    return ok
