#!/usr/bin/env python3
"""Финальная чистка лотов GufeShop на FunPay:
  * убирает «GufeShop», эмодзи-префиксы и номера #123 из RU и EN названий;
  * новым лотам (165) ставит чистые названия/описания из gufe_catalog.json;
  * чистит английские названия у старых лотов;
  * восстанавливает сообщение после оплаты.

Запуск: python3 fix_lots.py [--limit N] [--only-new] [--only-en]
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import time
from pathlib import Path

import config
from funpay_client import FunPayClient

BASE = Path(__file__).resolve().parent

EN_DESC = (
    "Digital product from GufeShop with 24/7 auto-delivery.\n\n"
    "What you get (ZIP archive / files, the link is sent to the chat automatically right after payment):\n"
    "• Ready-to-use materials listed in the product title\n"
    "• Step-by-step guide (guide.md / README) and quick-start checklist\n"
    "• All files open on PC and mobile; no special skills required\n\n"
    "How to use:\n1. Download and unzip the archive.\n2. Open guide.md and follow the steps.\n"
    "3. Make a backup before changing system files.\n\n"
    "Support: if the link does not arrive or a file will not open, message us in the deal chat.\n"
    "Digital goods: refunds after the link is delivered are not provided — ask before purchase.\n\n"
    "Review bonus: real avatar packs (18K avatars — https://disk.yandex.ru/d/Ng-z47cIsSkDrg, "
    "29K anime avatars — https://t.me/anmroom) are sent to the chat automatically after your review.\n"
    "GufeShop — digital goods with 24/7 auto-delivery. Come again!\n"
    "Saving up for a computer — every penny helps! Thank you for your support!"
)
PAYMENT_MSG = (
    "✅ Спасибо за покупку! Ссылка на товар — в сообщении выше. "
    "🎁 Бонус за отзыв (реальные паки аватарок: 18К — https://disk.yandex.ru/d/Ng-z47cIsSkDrg , "
    "29К аниме — https://t.me/anmroom) придёт в этот чат автоматически после отзыва. "
    "🏷 GufeShop — цифровые товары с автовыдачей 24/7. Приходите ещё!"
)
PAYMENT_MSG_EN = (
    "Thank you for your purchase! Your download link is in the message above. "
    "Review bonus (real avatar packs: 18K — https://disk.yandex.ru/d/Ng-z47cIsSkDrg , "
    "29K anime — https://t.me/anmroom) will arrive in this chat automatically after your review. "
    "GufeShop — digital goods with 24/7 auto-delivery. Come again!"
)


def clean_en_title(raw: str, fallback: str = "") -> str:
    t = str(raw or "").strip()
    t = re.sub(r"\s*\|.*$", "", t)
    t = re.sub(r"GufeShop", "", t, flags=re.I)
    t = t.replace("⚡", " ")
    t = re.sub(r"(?:^|\s)(?:#|№)\s*\d+\b", " ", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" -–—:|")
    # убираем кириллицу (FunPay не принимает её в EN-поле)
    t = re.sub(r"[А-Яа-яЁё]+", "", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" -–—:,")
    if len(t) < 18:
        t = fallback or "Digital product — guide, files and settings pack (RU)"
    if len(t) > 90:
        t = t[:90].rsplit(" ", 1)[0]
    return t


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only-new", action="store_true")
    ap.add_argument("--only-en", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.CRITICAL)
    cat = {str(x["id"]): x for x in json.loads((BASE / "gufe_catalog.json").read_text(encoding="utf-8"))}
    by_offer = {str(x["funpay_offer_id"]): x for x in cat.values() if x.get("funpay_offer_id")}
    old_offers = set(by_offer.keys())
    client = FunPayClient()
    client.connect()
    lots = [l for l in client.get_my_lots() if str(l["id"]) != str(config.LOT_ID)]
    # новые лоты — те, которых нет в gufe_catalog как offer_id
    targets = []
    for l in lots:
        oid = str(l["id"])
        title = l.get("title") or ""
        is_new = oid not in old_offers
        if args.only_new and not is_new:
            continue
        if is_new:
            m = re.search(r"#\s*(\d+)", title)
            if not m:
                continue
            cid = str(int(m.group(1)))
            item = cat.get(cid)
            if not item:
                print("SKIP new без каталога:", oid, title[:60])
                continue
            targets.append((oid, is_new, item))
        else:
            targets.append((oid, False, by_offer[oid]))
    if args.limit:
        targets = targets[: args.limit]
    print(f"К обработке: {len(targets)} лотов (новых: {sum(1 for x in targets if x[1])})", flush=True)

    done = 0
    errors = 0
    for idx, (oid, is_new, item) in enumerate(targets, 1):
        attempts = 0
        while attempts < 5:
            attempts += 1
            try:
                f = client._get_lot_fields(int(oid))
                fl = f.fields
                changed = False
                if is_new and not args.only_en:
                    want_title = item["title"]
                    if f.title_ru != want_title:
                        f.title_ru = want_title
                        changed = True
                    if f.description_ru != item["description"]:
                        f.description_ru = item["description"]
                        changed = True
                    if not f.active:
                        f.active = True
                    if not f.amount:
                        f.amount = 50
                # английское название — чистим всегда, если есть GufeShop/#/кириллица
                if f.title_en:
                    cleaned = clean_en_title(f.title_en)
                    if cleaned != f.title_en:
                        f.title_en = cleaned
                        changed = True
                # английское описание: если было с GufeShop-шаблоном или пустое — ставим чистое
                if (fl.get("fields[desc][en]") or "").strip() == "" or "GufeShop" in (fl.get("fields[desc][en]") or ""):
                    if (fl.get("fields[desc][en]") or "") != EN_DESC:
                        f.description_en = EN_DESC
                        changed = True
                # сообщение после оплаты
                if (fl.get("fields[payment_msg][ru]") or "") != PAYMENT_MSG:
                    fl["fields[payment_msg][ru]"] = PAYMENT_MSG
                    changed = True
                if f.title_en or fl.get("fields[desc][en]"):
                    if (fl.get("fields[payment_msg][en]") or "") != PAYMENT_MSG_EN:
                        fl["fields[payment_msg][en]"] = PAYMENT_MSG_EN
                        changed = True
                if not changed:
                    break
                client.acc.save_lot(f)
                done += 1
                if idx % 10 == 0 or idx <= 3:
                    print(f"[{idx}/{len(targets)}] OK {oid} | {f.title_ru[:60]}", flush=True)
                break
            except Exception as exc:
                msg = str(exc)
                if "429" in msg or "Too Many" in msg:
                    print(f"[{idx}] 429 на {oid} — пауза 90 сек...", flush=True)
                    time.sleep(90)
                elif "Заполните все поля" in msg or "ошибка запроса" in msg.lower():
                    body = ""
                    try:
                        body = exc.args[0].text[:250]
                    except Exception:
                        pass
                    print(f"[{idx}] ошибка {oid}: {body or msg[:150]}", flush=True)
                    errors += 1
                    break
                else:
                    print(f"[{idx}] retry {oid}: {msg[:100]}", flush=True)
                    time.sleep(5)
        time.sleep(1.8)
    print(f"Готово: обновлено {done}, ошибок {errors} из {len(targets)}")


if __name__ == "__main__":
    main()
