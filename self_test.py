#!/usr/bin/env python3
"""Самопроверка бота без FunPay: прогоняет выдачу, бонус и парсинг склада в dry-run."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="funpay_bot_test_"))
os.environ["DRY_RUN"] = "1"
os.environ["DB_FILE"] = str(_tmp / "test.db")
os.environ["SYNC_LOT_ON_DELIVERY"] = "0"
os.environ["AUTO_UPDATE_LOT"] = "0"
os.environ["SYNC_LOT_ON_DELIVERY"] = "0"
os.environ["BONUS_ENABLED"] = "1"
os.environ["BONUS_MIN_STARS"] = "0"
os.environ["DELIVERY_MODE"] = "chat"
os.environ["TELEGRAM_BOT_TOKEN"] = ""
os.environ["TELEGRAM_CHAT_ID"] = ""

import logging

logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(name)s | %(message)s")

import config  # noqa: E402
import db  # noqa: E402
import delivery  # noqa: E402
from funpay_client import make_client  # noqa: E402
from import_stock import parse_line  # noqa: E402


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print(f"OK  {msg}")


def main() -> None:
    db.init_db()
    added = db.add_accounts([("acc1@gmail.com", "pass1", ""), ("acc2@gmail.com", "pass2", "")], "main")
    added += db.add_accounts([("bonus1@gmail.com", "bpass1", "бонус")], "bonus")
    check(added == 3, "склад заполнен (2 основных + 1 бонусный)")
    check(db.free_count("main") == 2, "свободных основных: 2")
    check(db.free_count("bonus") == 1, "свободных бонусных: 1")

    client = make_client()
    client.connect()

    sent = delivery.deliver_order(client, "TEST-1", "buyer_test", 1, 0.90)
    check(sent == 1, "по заказу TEST-1 выдан 1 аккаунт")
    check(db.free_count("main") == 1, "на складе остался 1 основной")
    check(db.delivered_count("TEST-1") == 1, "в базе отмечена выдача 1/1")

    dup = delivery.deliver_order(client, "TEST-1", "buyer_test", 1, 0.90)
    check(dup == 0, "повторный вызов по тому же заказу ничего не выдаёт")

    bonus = delivery.try_give_bonus(client, "TEST-1")
    check(bonus is True, "бонус за отзыв выдан")
    check(db.free_count("bonus") == 0, "бонусный склад опустел")
    row = db.get_order_row("TEST-1")
    check(row is not None and row["bonus_given"] == 1, "в базе отмечен выданный бонус")
    check(delivery.try_give_bonus(client, "TEST-1") is False, "повторно бонус не выдаётся")

    # заказ на 2 аккаунта — на складе ровно 2 (acc2 + acc3)
    db.add_accounts([("acc3@gmail.com", "pass3", "")], "main")
    sent2 = delivery.deliver_order(client, "TEST-2", "buyer_two", 2, 1.80)
    check(sent2 == 2, "по заказу TEST-2 выдано 2 аккаунта")
    check(db.free_count("main") == 0, "основной склад пуст")

    # заказ на 2 аккаунта, а на складе только 1
    db.add_accounts([("acc4@gmail.com", "pass4", "")], "main")
    sent3 = delivery.deliver_order(client, "TEST-3", "buyer_three", 2, 1.80)
    check(sent3 == 1, "при нехватке склада выдаётся сколько есть (1 из 2)")
    check(db.delivered_count("TEST-3") == 1, "в базе отмечено 1/2")
    check(db.get_order_row("TEST-3")["amount"] == 2, "в базе сохранено, что заказ на 2 шт.")

    check(parse_line("mail@gmail.com:secret") == ("mail@gmail.com", "secret", ""), "парсинг login:password")
    check(parse_line("mail@gmail.com:secret:доп") == ("mail@gmail.com", "secret", "доп"), "парсинг login:password:доп")
    check(parse_line("# комментарий") is None, "комментарии пропускаются")
    check(parse_line("") is None, "пустые строки пропускаются")

    # режим встроенной автовыдачи FunPay
    config.DELIVERY_MODE = "funpay_auto"
    db.add_accounts([("acc5@gmail.com", "pass5", "")], "main")
    sent_auto = delivery.deliver_order(client, "TEST-AUTO", "buyer_auto", 1, 0.90)
    check(sent_auto == 1, "funpay_auto: заказ отмечен выданным")
    check(db.free_count("main") == 0, "funpay_auto: аккаунт списан со склада")
    check(db.delivered_count("TEST-AUTO") == 1, "funpay_auto: в базе 1/1")
    config.DELIVERY_MODE = "chat"

    ok, wait = client.raise_lot()
    check(ok is True, "подъём лота (эмуляция) проходит")
    client.update_lot(1)
    check(True, "обновление лота (эмуляция) проходит")

    print("\nВСЕ ПРОВЕРКИ ПРОЙДЕНЫ")


if __name__ == "__main__":
    main()
