"""Фоновые задачи: поднятие лотов, выдача бонусов за отзывы, обновление сессии."""
from __future__ import annotations

import logging
import random
import threading
import time

import config
import db
import delivery
import gshop

log = logging.getLogger("scheduler")


def _interval_seconds() -> float:
    return config.RAISE_INTERVAL_HOURS * 3600 + random.uniform(0, config.RAISE_JITTER_MINUTES * 60)


def _get_groups(client) -> list[tuple[int, int, str]]:
    """Уникальные пары (категория, подкатегория) для всех лотов продавца."""
    groups: dict[tuple[int, int], str] = {}
    try:
        my_lots = client.get_my_lots()
    except Exception as exc:
        log.warning("Не удалось получить список лотов для подъёма: %s", exc)
        my_lots = []
    for lot in my_lots:
        cid = int(lot.get("category_id") or 0)
        sid = int(lot.get("subcategory_id") or 0)
        if cid and sid:
            groups[(cid, sid)] = lot.get("subcategory") or ""
    # CPM-лот на случай, если список не получился
    if config.CATEGORY_ID and config.SUBCATEGORY_ID:
        groups.setdefault((int(config.CATEGORY_ID), int(config.SUBCATEGORY_ID)), "CPM")
    return [(cid, sid, name) for (cid, sid), name in groups.items()]


def _interval_seconds() -> float:
    base = max(1.0, config.RAISE_INTERVAL_HOURS) * 3600
    return base + random.uniform(0, config.RAISE_JITTER_MINUTES * 60)


def raise_loop(client, stop_event: threading.Event) -> None:
    """Поднимает ВСЕ лоты продавца 24/7: каждая подкатегория по своему таймеру ~4 ч."""
    groups: list[tuple[int, int, str]] | None = None
    last_groups_at = 0.0
    while not stop_event.is_set():
        now = time.time()
        if groups is None or now - last_groups_at > 1800:
            groups = _get_groups(client)
            last_groups_at = now
            log.info("Подъём лотов: групп подкатегорий %s", len(groups))

        if not groups:
            # dry-run или список недоступен — старый одиночный подъём
            next_at = float(db.get_kv("next_raise_at") or 0)
            if next_at <= 0:
                next_at = now
            if now >= next_at:
                try:
                    ok, wait = client.raise_lot()
                except Exception as exc:
                    log.exception("Ошибка подъёма лота: %s", exc)
                    ok, wait = False, 0
                if ok:
                    nxt = time.time() + _interval_seconds()
                    db.set_kv("next_raise_at", str(int(nxt)))
                    log.info("Лот поднят. Следующий подъём через %.1f ч", (nxt - time.time()) / 3600)
                elif wait:
                    db.set_kv("next_raise_at", str(int(time.time() + wait + 30)))
                else:
                    db.set_kv("next_raise_at", str(int(time.time() + 600)))
        else:
            raised = 0
            for cid, sid, name in groups:
                if stop_event.is_set():
                    break
                key = f"next_raise_g:{cid}:{sid}"
                try:
                    next_at = float(db.get_kv(key) or 0)
                except ValueError:
                    next_at = 0.0
                if next_at <= 0:
                    next_at = time.time()  # первый запуск — поднимаем сразу
                if time.time() < next_at:
                    continue
                try:
                    ok, wait = client.raise_lots_group(cid, sid)
                except Exception as exc:
                    log.warning("Подъём %s/%s (%s): ошибка: %s", cid, sid, name, exc)
                    ok, wait = False, 0
                if ok:
                    nxt = time.time() + _interval_seconds()
                    db.set_kv(key, str(int(nxt)))
                    raised += 1
                    log.info("Поднята подкатегория %s (%s/%s), следующая через %.1f ч",
                             name, cid, sid, (nxt - time.time()) / 3600)
                elif wait:
                    db.set_kv(key, str(int(time.time() + wait + 30)))
                    log.info("Подъём %s (%s/%s): ждём %s сек", name, cid, sid, int(wait + 30))
                else:
                    db.set_kv(key, str(int(time.time() + 600)))
                    log.warning("Подъём %s (%s/%s) не удался — повтор через 10 мин", name, cid, sid)
                stop_event.wait(2.5)
            if raised:
                log.info("За цикл поднято подкатегорий: %s", raised)

        # Освежаем CPM-лот не чаще раза в час (чтобы не тратить лимит запросов FunPay)
        if config.AUTO_UPDATE_LOT and config.LOT_ID:
            try:
                last_sync = float(db.get_kv("last_cpm_sync_at") or 0)
            except ValueError:
                last_sync = 0.0
            if time.time() - last_sync >= 3600:
                try:
                    delivery.sync_lot(client)
                    db.set_kv("last_cpm_sync_at", str(int(time.time())))
                except Exception as exc:
                    log.warning("sync_lot: %s", exc)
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
                        if not db.gshop_get_order(order_id):
                            try:
                                delivery.send_new_year_prompt(client, order_id)
                            except Exception as exc:
                                log.warning("NY prompt #%s: %s", order_id, exc)
        except Exception as exc:
            log.warning("Ошибка проверки отзывов: %s", exc)
        try:
            gshop.process_reviews(client)
        except Exception as exc:
            log.warning("GufeShop: ошибка проверки отзывов: %s", exc)
        stop_event.wait(max(240, config.REVIEW_POLL_INTERVAL))


def reconcile_loop(client, stop_event: threading.Event) -> None:
    """Периодически сверяет заказы FunPay со складом — на случай пропущенных событий."""
    if config.DELIVERY_MODE != "funpay_auto" or not config.LOT_ID:
        return
    interval = max(300, config.RECONCILE_INTERVAL)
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


def gshop_loop(client, stop_event: threading.Event) -> None:
    """GufeShop 24/7 с щадящим лимитом запросов: FunPay банит за частые запросы (429)."""
    cycle = 0
    while not stop_event.wait(60):
        cycle += 1
        if cycle % 5 == 1:  # раз в 5 минут
            try:
                gshop.scan_orders(client, announce=True)
            except Exception as exc:
                log.warning("GufeShop scan: %s", exc)
        if cycle % 4 == 2:  # раз в 4 минуты
            try:
                gshop.process_reviews(client)
            except Exception as exc:
                log.warning("GufeShop reviews: %s", exc)
        if cycle % 15 == 3:  # раз в 15 минут, по 3 лота
            try:
                msg_fix = gshop.fix_bad_lots(client, limit=3)
                if "плохих названий нет" not in msg_fix:
                    log.info(msg_fix)
            except Exception as exc:
                log.warning("GufeShop fix_bad_lots: %s", exc)
        if cycle % 20 == 4:  # раз в 20 минут, по 3 лота
            try:
                msg = gshop.sync_batch(client, limit=3)
                log.info(msg)
            except Exception as exc:
                log.warning("GufeShop sync: %s", exc)
        if cycle % 30 == 5:
            try:
                gshop.auto_import_stock()
            except Exception as exc:
                log.warning("GufeShop auto_import: %s", exc)


def telegraph_loop(client, stop_event: threading.Event) -> None:
    """Постепенно публикует оставшиеся гайды на telegra.ph (с учётом FLOOD_WAIT)."""
    wait_sec = 300
    while not stop_event.wait(wait_sec):
        try:
            import publish_telegraph
            done, flood = publish_telegraph.publish_pending(limit=8)
            if flood:
                wait_sec = min(max(flood + 30, 120), 3600)
                log.info("telegraph: FLOOD_WAIT, следующая попытка через %s сек", wait_sec)
            else:
                if done:
                    log.info("telegraph: опубликовано страниц: %s", done)
                wait_sec = 1200
        except Exception as exc:
            log.warning("telegraph_loop: %s", exc)
            wait_sec = 1200
