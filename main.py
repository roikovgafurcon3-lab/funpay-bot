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
    notifier.send(
        f"🛒 Новый заказ #{ev.order_id}\nПокупатель: {ev.buyer}\n"
        f"Кол-во: {ev.amount}\nСумма: {ev.price:.2f}₽"
    )
    if db.delivered_count(ev.order_id) >= ev.amount:
        log.info("Заказ #%s уже выдан ранее — пропускаю", ev.order_id)
        return

    delivery.deliver_order(client, ev.order_id, ev.buyer, ev.amount, ev.price)


def startup(client) -> None:
    """Проверки и догоняющая выдача при старте."""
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
            f"✅ Бот запущен.\n"
            f"Лот: {config.LOT_ID} ({config.LOT_PRICE:.2f}₽)\n"
            f"Основных на складе: {stats['main']['free']}\n"
            f"Бонусных на складе: {stats['bonus']['free']}"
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


def main() -> None:
    setup_logging()
    log.info("=== Запуск FunPay-бота (dry-run=%s) ===", config.DRY_RUN)
    db.init_db()
    client = make_client()
    client.connect()
    startup(client)

    stop_event = threading.Event()
    threads = [
        threading.Thread(target=scheduler.raise_loop, args=(client, stop_event), name="raise", daemon=True),
        threading.Thread(target=scheduler.review_loop, args=(client, stop_event), name="review", daemon=True),
        threading.Thread(target=scheduler.reconcile_loop, args=(client, stop_event), name="reconcile", daemon=True),
        threading.Thread(target=scheduler.relogin_loop, args=(client, stop_event), name="relogin", daemon=True),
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
            except Exception as exc:
                log.warning("Слушатель событий остановился: %s. Переподключаюсь...", exc)
                time.sleep(10)
                try:
                    client.connect()
                except Exception as conn_exc:
                    log.warning("Переподключение не удалось: %s", conn_exc)
                    time.sleep(20)
    except KeyboardInterrupt:
        log.info("Остановка по Ctrl+C...")
    finally:
        stop_event.set()
        log.info("Бот остановлен")


if __name__ == "__main__":
    main()
