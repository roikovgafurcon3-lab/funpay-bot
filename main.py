#!/usr/bin/env python3
"""Точка входа FunPay-бота: автовыдача, поднятие лотов, бонус за отзыв."""
from __future__ import annotations

import logging
import sys
import threading
import time

import config
import db
import delivery
import gshop
import notifier
import scheduler
import tg_commands
from funpay_client import NewOrderEvent, make_client

log = logging.getLogger("main")


def setup_logging() -> None:
    config.LOG_DIR.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    fh = logging.FileHandler(config.LOG_DIR / "bot.log", encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)

    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)

    # меньше шума от библиотек
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def handle_new_order(client, ev: NewOrderEvent) -> None:
    log.info(
        "Новый заказ #%s | покупатель: %s | кол-во: %s | цена: %.2f₽",
        ev.order_id, ev.buyer, ev.amount, ev.price,
    )
    # GufeShop: цифровые лоты (своя логика сообщений/бонусов, без списания аккаунтов)
    try:
        if gshop.handle_new_order(client, ev):
            return
    except Exception as exc:
        log.exception("GufeShop: ошибка обработки заказа #%s: %s", ev.order_id, exc)

    # CPM-ответ (про машину) отправляем ТОЛЬКО для заказов Car Parking Multiplayer
    if db.gshop_get_order(ev.order_id):
        return
    if getattr(ev, "title", "") and not delivery.is_cpm_title(ev.title):
        try:
            info = client.order_info(ev.order_id)
            title = info.get("title") or ""
        except Exception:
            title = ev.title
        if gshop.find_item_by_title(title) is not None:
            try:
                gshop.handle_new_order(client, ev)
            except Exception as exc:
                log.exception("GufeShop: повторная обработка #%s: %s", ev.order_id, exc)
            return
        if not delivery.is_cpm_title(title):
            log.warning("Заказ #%s с неизвестным товаром «%s» — не отправляю CPM-инструкцию", ev.order_id, title[:80])
            return

    notifier.send(
        f"🛒 Новый заказ #{ev.order_id}\nПокупатель: {ev.buyer}\n"
        f"Кол-во: {ev.amount}\nСумма: {ev.price:.2f}₽"
    )
    if db.delivered_count(ev.order_id) >= ev.amount:
        log.info("Заказ #%s уже выдан ранее — пропускаю", ev.order_id)
        return
    # Заказ существовал до первого запуска бота (старая история) — не выдаём повторно
    row = db.get_order_row(ev.order_id)
    baseline = db.review_baseline_at()
    if row is not None and baseline > 0 and int(row.get("created_at") or 0) < baseline:
        log.info("Заказ #%s из старой истории — пропускаю", ev.order_id)
        return

    delivery.deliver_order(client, ev.order_id, ev.buyer, ev.amount, ev.price)


def startup(client) -> None:
    """Проверки и догоняющая выдача при старте."""
    # Первый запуск: все заказы, существовавшие до нас, считаем старыми.
    # Иначе сверка/отзывы примут историю за новые заказы и повторно раздадут аккаунты.
    if not db.get_kv("orders_initialized"):
        if config.DELIVERY_MODE == "funpay_auto" and config.LOT_ID:
            try:
                for ev in client.recent_orders():
                    db.mark_order_processed(ev.order_id, ev.buyer, ev.amount, ev.price, ev.amount)
                    db.set_kv(f"bonus_blocked:{ev.order_id}", "1")
            except Exception as exc:
                log.warning("Не удалось зафиксировать старые заказы: %s", exc)
        db.set_kv("orders_initialized", "1")
        log.info("Первый запуск: старые заказы зафиксированы, повторная выдача отключена")

    # В режиме funpay_auto подхватываем аккаунты, которые уже лежат в лоте,
    # и сверяем пропущенные заказы (оплаченные / с отзывами)
    if config.DELIVERY_MODE == "funpay_auto" and config.LOT_ID:
        try:
            delivery.import_lot_secrets(client)
        except Exception as exc:
            log.warning("Не удалось импортировать секреты лота: %s", exc)
        try:
            delivery.reconcile_orders(client)
        except Exception as exc:
            log.warning("Не удалось сверить заказы при старте: %s", exc)
        try:
            # При старте всегда приводим лот к актуальной цене/складу
            delivery.sync_lot(client)
        except Exception as exc:
            log.warning("Не удалось обновить лот при старте: %s", exc)
    try:
        gshop.scan_orders(client, announce=True)
    except Exception as exc:
        log.warning("GufeShop: сверка заказов при старте не удалась: %s", exc)
    try:
        gshop.auto_import_stock()
    except Exception as exc:
        log.warning("Автопополнение склада: %s", exc)

    stats = db.stats()
    log.info(
        "Склад: основных %s (продано %s), бонусных %s (продано %s) | заказов в базе: %s",
        stats["main"]["free"], stats["main"]["sold"],
        stats["bonus"]["free"], stats["bonus"]["sold"], stats["orders"],
    )
    if stats["main"]["free"] == 0:
        log.warning("На складе нет свободных аккаунтов! Пополните: python3 import_stock.py файл.txt")
        notifier.send("⚠️ Бот запущен, но склад основных аккаунтов пуст!")
    else:
        notifier.send(
            f"✅ Бот на связи!\n"
            f"Лот CPM: {config.LOT_ID} ({config.LOT_PRICE:.2f}₽)\n"
            f"Основных на складе: {stats['main']['free']}\n"
            f"Бонусных на складе: {stats['bonus']['free']}\n"
            f"{gshop.stock_lines()}\n"
            f"👑 Ты админ. /help — все команды."
        )

    if not config.LOT_ID:
        if config.AUTO_CREATE_LOT and config.TEMPLATE_LOT_ID:
            try:
                amount = min(db.free_count("main"), config.LOT_AMOUNT_MAX)
                client.update_lot(amount, create_from_template=True)
                log.info("Лот создан из шаблона, количество: %s", amount)
            except Exception as exc:
                log.exception("Не удалось создать лот из шаблона: %s", exc)
        else:
            log.warning(
                "LOT_ID=0: бот НЕ будет поднимать и обновлять лот. "
                "Создайте лот на FunPay и впишите его ID в .env (или включите AUTO_CREATE_LOT=1)"
            )

    # Догоняем оплаченные заказы, которые не были выданы из-за простоя.
    # Только в режиме chat: при встроенной автовыдаче FunPay уже выдал аккаунт сам,
    # а заказ висит в статусе "оплачен", пока покупатель не нажмёт "Подтвердить".
    if config.DELIVERY_MODE == "chat":
        try:
            for ev in client.paid_orders():
                handle_new_order(client, ev)
        except Exception as exc:
            log.warning("Не удалось проверить оплаченные заказы при старте: %s", exc)


def connect_with_retry(client, stop_event: threading.Event, first_delay: int = 5, max_delay: int = 300) -> bool:
    """Входит на FunPay и никогда не завершает бота из-за ошибки входа.

    При неверном/просроченном ключе, сетевой ошибке или капче — пишет в лог,
    уведомляет админа (не чаще раза в 10 минут) и повторяет с нарастающей паузой.
    """
    delay = first_delay
    attempt = 0
    while not stop_event.is_set():
        attempt += 1
        try:
            client.connect()
            if attempt > 1:
                log.info("Вход на FunPay восстановлен (попытка %s)", attempt)
            return True
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            log.error("Не удалось войти на FunPay (попытка %s): %s", attempt, exc)
            try:
                last = float(db.get_kv("last_login_alert") or 0)
                if time.time() - last >= 600:
                    db.set_kv("last_login_alert", str(int(time.time())))
                    notifier.send(
                        f"⚠️ Не удалось войти на FunPay: {str(exc)[:200]}\n"
                        f"Бот продолжает попытки входа каждые ~{delay} сек."
                    )
            except Exception:
                pass
            stop_event.wait(delay)
            delay = min(delay * 2, max_delay)
    return False


def main() -> None:
    setup_logging()
    log.info("=== Запуск FunPay-бота (dry-run=%s) ===", config.DRY_RUN)
    db.init_db()
    client = make_client()

    stop_event = threading.Event()
    # Бесконечно пытаемся войти — при проблемах со входом бот не выключается
    if not connect_with_retry(client, stop_event):
        return
    try:
        startup(client)
    except Exception as exc:
        log.exception("Ошибка при старте (продолжаю работу): %s", exc)

    threads = [
        threading.Thread(target=scheduler.raise_loop, args=(client, stop_event), name="raise", daemon=True),
        threading.Thread(target=scheduler.review_loop, args=(client, stop_event), name="review", daemon=True),
        threading.Thread(target=scheduler.reconcile_loop, args=(client, stop_event), name="reconcile", daemon=True),
        threading.Thread(target=scheduler.relogin_loop, args=(client, stop_event), name="relogin", daemon=True),
        threading.Thread(target=scheduler.gshop_loop, args=(client, stop_event), name="gshop", daemon=True),
        threading.Thread(target=scheduler.telegraph_loop, args=(client, stop_event), name="telegraph", daemon=True),
        threading.Thread(target=tg_commands.tg_loop, args=(client, stop_event), name="telegram", daemon=True),
    ]
    for t in threads:
        t.start()

    log.info("Бот работает. Для остановки нажмите Ctrl+C")
    try:
        while not stop_event.is_set():
            try:
                for ev in client.events():
                    try:
                        handle_new_order(client, ev)
                    except Exception as exc:
                        log.exception("Ошибка обработки заказа #%s: %s", ev.order_id, exc)
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                log.warning("Слушатель событий остановился: %s. Переподключаюсь...", exc)
                stop_event.wait(5)
                # При истёкшей сессии/ошибке входа просто бесконечно переподключаемся
                connect_with_retry(client, stop_event)
    except KeyboardInterrupt:
        log.info("Остановка по Ctrl+C...")
    finally:
        stop_event.set()
        log.info("Бот остановлен")


if __name__ == "__main__":
    main()
