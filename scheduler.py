"""Фоновые задачи: поднятие лотов, выдача бонусов за отзывы, обновление сессии."""
from __future__ import annotations

import logging
import random
import threading
import time

import config
import db
import delivery

log = logging.getLogger("scheduler")


def _interval_seconds() -> float:
    return config.RAISE_INTERVAL_HOURS * 3600 + random.uniform(0, config.RAISE_JITTER_MINUTES * 60)


def raise_loop(client, stop_event: threading.Event) -> None:
    """Поднимает лот каждые ~4 часа (с небольшим разбросом)."""
    next_raise_at = float(db.get_kv("next_raise_at") or 0)
    if next_raise_at <= 0:
        # Первый запуск: поднимем сразу (если FunPay разрешит), потом по интервалу
        next_raise_at = time.time()

    while not stop_event.is_set():
        now = time.time()
        if now >= next_raise_at:
            try:
                ok, wait = client.raise_lot()
            except Exception as exc:
                log.exception("Ошибка подъёма лота: %s", exc)
                ok, wait = False, 0

            if ok:
                nxt = time.time() + _interval_seconds()
                db.set_kv("next_raise_at", str(int(nxt)))
                next_raise_at = nxt
                log.info(
                    "Лот поднят. Следующий подъём примерно через %.1f ч",
                    (nxt - time.time()) / 3600,
                )
            elif wait:
                nxt = time.time() + wait + 30
                db.set_kv("next_raise_at", str(int(nxt)))
                next_raise_at = nxt
                log.info("Повторю подъём через %s сек", int(wait + 30))
            else:
                next_raise_at = time.time() + 600
                log.warning("Подъём не удался, попробую через 10 минут")

            # Заодно освежаем лот (количество/секреты)
            if config.AUTO_UPDATE_LOT and config.LOT_ID:
                delivery.sync_lot(client)
        stop_event.wait(config.RAISE_CHECK_INTERVAL)


def review_loop(client, stop_event: threading.Event) -> None:
    """Проверяет оплаченные и закрытые заказы: ответ на отзыв и бонус за отзыв.

    Отзыв может появиться и у оплаченного (PAID) заказа, пока покупатель ещё
    не нажал «Подтвердить», поэтому PAID-заказы тоже нужно проверять.
    """
    if not (config.BONUS_ENABLED or config.REVIEW_REPLY_ENABLED):
        log.info("Отзывы не обрабатываются (BONUS_ENABLED=0 и REVIEW_REPLY_ENABLED=0)")
        return

    while not stop_event.is_set():
        try:
            pending = db.delivered_orders()
            if pending:
                visible = set(client.closed_order_ids())
                try:
                    visible.update(o.order_id for o in client.paid_orders())
                except Exception as exc:
                    log.warning("Не удалось получить оплаченные заказы для проверки отзывов: %s", exc)
                for order_id in pending:
                    if order_id in visible:
                        delivery.process_review(client, order_id)
        except Exception as exc:
            log.warning("Ошибка проверки отзывов: %s", exc)
        stop_event.wait(config.REVIEW_POLL_INTERVAL)


def reconcile_loop(client, stop_event: threading.Event) -> None:
    """Периодически сверяет заказы FunPay со складом — на случай пропущенных событий."""
    if config.DELIVERY_MODE != "funpay_auto" or not config.LOT_ID:
        return
    interval = max(30, config.RECONCILE_INTERVAL)
    while not stop_event.wait(interval):
        try:
            delivery.reconcile_orders(client)
        except Exception as exc:
            log.warning("Ошибка сверки заказов: %s", exc)


def relogin_loop(client, stop_event: threading.Event) -> None:
    """Периодически обновляет сессию FunPay, чтобы golden_key/сессия не протухли."""
    if config.RELOGIN_INTERVAL_MIN <= 0:
        return
    interval = config.RELOGIN_INTERVAL_MIN * 60
    while not stop_event.wait(interval):
        try:
            client.relogin()
        except Exception as exc:
            log.warning("Не удалось обновить сессию: %s", exc)
