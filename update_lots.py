#!/usr/bin/env python3
"""Массовое обновление лотов GufeShop на FunPay: чистые названия, подробные описания,
восстановление автовыдачи (secrets/auto_delivery) для лотов, где её не было.

Запуск: python3 update_lots.py [--limit N] [--dry]
"""
from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path

import config
from funpay_client import FunPayClient

BASE = Path(__file__).resolve().parent
PAYMENT_MSG = (
    "✅ Спасибо за покупку! Ссылка на товар — в сообщении выше. "
    "🎁 Бонус за отзыв (GufeShop Bonus Pack) придёт в этот чат автоматически после отзыва. "
    "🏷 GufeShop — цифровые товары с автовыдачей 24/7. Приходите ещё!"
)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.WARNING)
    cat = {str(x.get("funpay_offer_id")): x for x in json.loads((BASE / "gufe_catalog.json").read_text(encoding="utf-8"))
           if x.get("funpay_offer_id")}
    old = {str(x["id"]): x for x in json.loads((BASE / "lots_fields.json").read_text(encoding="utf-8"))}
    links = json.loads((BASE / "gshop_links.json").read_text(encoding="utf-8"))
    client = FunPayClient()
    client.connect()

    ids = sorted(old.keys(), key=lambda x: int(x))
    if args.limit:
        ids = ids[: args.limit]
    done = 0
    errors = 0
    for oid in ids:
        item = cat.get(oid)
        if not item:
            continue
        info = old[oid]
        try:
            fields = client._get_lot_fields(int(oid))
            fields.title_ru = item["title"]
            fields.description_ru = item["description"]
            # не трогаем цену/наличие, только гарантируем активность
            if not fields.active:
                fields.active = True
            if not fields.amount:
                fields.amount = 50
            if info.get("secrets_n", 0) == 0:
                link = links.get(oid) or ""
                if link:
                    fields.fields["secrets"] = "\n".join([link] * 50)
                    fields.fields["auto_delivery"] = "on"
                    fields.amount = 50
            # сообщение после оплаты (автовыдача FunPay показывает его покупателю)
            fields.fields["fields[payment_msg][ru]"] = PAYMENT_MSG
            if args.dry:
                print("DRY", oid, item["title"])
            else:
                client.acc.save_lot(fields)
                done += 1
                if done % 10 == 0:
                    print(f"обновлено {done}/{len(ids)} (последний {oid})", flush=True)
            time.sleep(1.6)
        except Exception as exc:
            errors += 1
            print(f"ERR {oid}: {exc}", flush=True)
            time.sleep(2.0)
    print(f"Готово: обновлено {done}, ошибок {errors} из {len(ids)}")


if __name__ == "__main__":
    main()
