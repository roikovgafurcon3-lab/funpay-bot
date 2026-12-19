#!/usr/bin/env python3
"""Чистка ссылок sfunpay/контактов + авто-выдача и заметный текст «АВТОВЫДАЧА» во всех лотах."""
from __future__ import annotations

import argparse
import json
import logging
import re
import time
from pathlib import Path

import config
import db
import gshop
from funpay_client import FunPayClient

BASE = Path(__file__).resolve().parent
BAD_RE = re.compile(r"https?://[^\s]*(?:sfunpay\.com|k5a7obv9x9mq3ii330yz)[^\s]*", re.I)
AUTO_LINE_RU = "⚡⚡⚡ АВТОВЫДАЧА 24/7 — товар приходит сразу после оплаты! ⚡⚡⚡\n\n"
AUTO_LINE_EN = "24/7 AUTO-DELIVERY — you get the product right after payment!\n\n"
NEW_BONUS = "🎁 Бонус за отзыв: GufeShop Bonus Pack (реальные аватарки) — придёт автоматически после отзыва."
BONUS_RE = re.compile(r"🎁 Бонус за отзыв:.*?— придёт автоматически после отзыва\.", re.S)


def fix_bonus_text(text: str) -> str:
    if not text:
        return text
    out = BONUS_RE.sub(NEW_BONUS, text)
    if "🎁 Бонус за отзыв" not in out and "🏷 GufeShop" in out:
        out = out.replace("🏷 GufeShop", NEW_BONUS + "\n\n🏷 GufeShop", 1)
    return out


def clean_bad(text: str) -> str:
    if not text:
        return text
    out = BAD_RE.sub("", text)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip() if out != text else text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--check-only", action="store_true")
    args = ap.parse_args()
    logging.disable(logging.CRITICAL)
    db.init_db()
    links = gshop.load_links()
    client = FunPayClient()
    client.connect()
    lots = [l for l in client.get_my_lots() if str(l["id"]) != str(config.LOT_ID)]
    if args.limit:
        lots = lots[: args.limit]
    print(f"Лотов к обработке: {len(lots)}", flush=True)
    found_bad = []
    bonus_fixed = 0
    fixed_auto = 0
    fixed_text = 0
    fixed_url = 0
    errors = 0
    for idx, lot in enumerate(lots, 1):
        oid = str(lot["id"])
        attempts = 0
        while attempts < 5:
            attempts += 1
            try:
                f = client._get_lot_fields(int(oid))
                fl = f.fields
                changed = False
                url_hit = False
                for k, v in list(fl.items()):
                    if not isinstance(v, str) or "sfunpay" not in v.lower() and "k5a7obv" not in v.lower():
                        continue
                    url_hit = True
                    nv = clean_bad(v)
                    if k == "fields[desc][ru]":
                        f.description_ru = nv
                    elif k == "fields[desc][en]":
                        f.description_en = nv
                    else:
                        fl[k] = nv
                    changed = True
                if url_hit:
                    found_bad.append(oid)
                    fixed_url += 1

                # заменяем старый текст бонуса (GufeShop Bonus Pack 50 аватарок...) на новый
                ru_now = f.description_ru or ""
                ru_new = fix_bonus_text(ru_now)
                if ru_new != ru_now:
                    f.description_ru = ru_new
                    changed = True
                    bonus_fixed += 1
                en_now = f.description_en or ""
                en_new = en_now.replace(
                    "Review bonus (GufeShop Bonus Pack (50 avatars, 20 wallpapers, 10 themes, 5 checklists))",
                    "Review bonus: GufeShop Bonus Pack (real avatars)")
                if en_new != en_now:
                    f.description_en = en_new
                    changed = True

                if not args.check_only:
                    # заметная строка АВТОВЫДАЧА в начале описания
                    ru = f.description_ru or ""
                    if "АВТОВЫДАЧА 24/7" not in ru[:250]:
                        f.description_ru = AUTO_LINE_RU + ru
                        changed = True
                        fixed_text += 1
                    en = f.description_en or ""
                    if en and "AUTO-DELIVERY" not in en[:200]:
                        f.description_en = AUTO_LINE_EN + en
                        changed = True
                    # авто-выдача
                    chat_only = db.get_kv(f"gshop_chatonly:{oid}") == "1"
                    link = links.get(oid, "")
                    if not link:
                        item = gshop.find_item_by_title(f.title_ru or "")
                        if item:
                            link = links.get(str(item.get("funpay_offer_id") or ""), "")
                            if link:
                                links[oid] = link
                    secrets = [x.strip() for x in (fl.get("secrets") or "").splitlines() if x.strip()]
                    auto = fl.get("auto_delivery") == "on"
                    amount = int(f.amount or 0) if f.amount else 0
                    if link and not chat_only and (not secrets or not auto or amount < 5):
                        fl["secrets"] = "\n".join([link] * 50)
                        fl["auto_delivery"] = "on"
                        f.amount = 50
                        changed = True
                        fixed_auto += 1
                if not changed:
                    break
                client.acc.save_lot(f)
                if not args.check_only and url_hit is False:
                    pass
                # проверяем, не срезал ли FunPay автовыдачу
                if not args.check_only and not db.get_kv(f"gshop_chatonly:{oid}"):
                    item = gshop.find_item_by_title(f.title_ru or "")
                    link = links.get(oid, "") or (links.get(str(item.get("funpay_offer_id") or ""), "") if item else "")
                    if link and (not fl.get("secrets") or fl.get("auto_delivery") != "on"):
                        try:
                            d2 = client.get_lot_dict(oid)
                            if not d2.get("secrets") or not d2.get("auto_delivery"):
                                db.set_kv(f"gshop_chatonly:{oid}", "1")
                        except Exception:
                            pass
                break
            except Exception as exc:
                msg = str(exc)
                if "429" in msg:
                    print(f"[{idx}] 429 — ждём 90 сек", flush=True)
                    time.sleep(90)
                elif "Заполните все поля" in msg:
                    body = ""
                    try:
                        body = exc.args[0].text[:200]
                    except Exception:
                        pass
                    print(f"[{idx}] ERR {oid}: {body or msg[:120]}", flush=True)
                    errors += 1
                    break
                else:
                    print(f"[{idx}] retry {oid}: {msg[:90]}", flush=True)
                    time.sleep(4)
        if idx % 15 == 0:
            print(f"[{idx}/{len(lots)}] url_fixed={fixed_url} text={fixed_text} bonus={bonus_fixed} auto={fixed_auto} errors={errors}", flush=True)
        time.sleep(1.1)
    if links:
        gshop.LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"ГОТОВО: лотов {len(lots)}, ссылок sfunpay найдено/удалено: {len(found_bad)} ({found_bad[:10]}), "
          f"текст АВТОВЫДАЧА: {fixed_text}, бонус-текст: {bonus_fixed}, автовыдача включена: {fixed_auto}, ошибок: {errors}", flush=True)


if __name__ == "__main__":
    main()
