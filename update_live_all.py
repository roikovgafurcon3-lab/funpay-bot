#!/usr/bin/env python3
"""Финальное обновление всех живых лотов GufeShop:
  * payment_msg — новый текст без чужих ссылок;
  * ссылки выдачи — на telegra.ph (из telegraph_pages.json);
  * авто-выдача (secrets) — где поддерживается FunPay;
  * описание лота 85669181 — с пометкой «только штатные настройки, без читов».
"""
from __future__ import annotations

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
EN_PAY = ("Thank you for your purchase! Your download link is in the message above. "
          "Review bonus (GufeShop Bonus Pack - real avatars) will arrive in this chat automatically after your review. "
          "GufeShop - digital goods with 24/7 auto-delivery. Come again!")
NEW_BONUS = "🎁 Бонус за отзыв: GufeShop Bonus Pack (реальные аватарки) — придёт автоматически после отзыва."
BONUS_RE = re.compile(r"🎁 Бонус за отзыв:.*?— придёт автоматически после отзыва\.", re.S)
AUTO_LINE = "⚡⚡⚡ АВТОВЫДАЧА 24/7 — товар приходит сразу после оплаты! ⚡⚡⚡\n\n"
BAD_RE = re.compile(r"https?://[^\s]*(?:sfunpay\.com|k5a7obv9x9mq3ii330yz)[^\s]*", re.I)


def main():
    logging.disable(logging.CRITICAL)
    db.init_db()
    pages = json.loads((BASE / "telegraph_pages.json").read_text(encoding="utf-8")) if (BASE / "telegraph_pages.json").exists() else {}
    links = gshop.load_links()
    cat = {x["title"]: x for x in gshop.load_catalog()}
    radar_item = next((x for x in gshop.load_catalog() if x["id"] == "87"), None)
    client = FunPayClient(); client.connect()
    lots = [l for l in client.get_my_lots() if str(l["id"]) != str(config.LOT_ID)]
    print("Лотов:", len(lots), "| страниц telegraph:", len(pages), flush=True)
    changed_cnt = 0
    errors = 0
    for idx, lot in enumerate(lots, 1):
        oid = str(lot["id"])
        attempts = 0
        while attempts < 4:
            attempts += 1
            try:
                f = client._get_lot_fields(int(oid))
                fl = f.fields
                changed = False
                # 1) payment_msg ru/en
                if (fl.get("fields[payment_msg][ru]") or "") != gshop.PAYMENT_MSG:
                    fl["fields[payment_msg][ru]"] = gshop.PAYMENT_MSG
                    changed = True
                if (fl.get("fields[desc][en]") or "").strip():
                    if (fl.get("fields[payment_msg][en]") or "") != EN_PAY:
                        fl["fields[payment_msg][en]"] = EN_PAY
                        changed = True
                # 2) описание: бонус-строка, АВТОВЫДАЧА, удаление sfunpay
                ru = f.description_ru or ""
                ru2 = BONUS_RE.sub(NEW_BONUS, ru)
                ru2 = BAD_RE.sub("", ru2).strip()
                if "🎁 Бонус за отзыв" not in ru2 and "🏷 GufeShop" in ru2:
                    ru2 = ru2.replace("🏷 GufeShop", NEW_BONUS + "\n\n🏷 GufeShop", 1)
                if "АВТОВЫДАЧА 24/7" not in ru2[:250]:
                    ru2 = AUTO_LINE + ru2
                if oid == "85669181" and radar_item and ru2 != radar_item["description"]:
                    ru2 = radar_item["description"]
                if ru2 != ru:
                    f.description_ru = ru2
                    changed = True
                # 3) ссылка на товар (telegra.ph приоритетно)
                link = ""
                if oid in pages and pages[oid].get("url"):
                    link = pages[oid]["url"]
                if not link:
                    link = links.get(oid, "")
                    if not link:
                        item = cat.get(f.title_ru or "") or gshop.find_item_by_title(f.title_ru or "")
                        if item:
                            link = links.get(str(item.get("funpay_offer_id") or ""), "")
                if link and links.get(oid) != link:
                    links[oid] = link
                chat_only = db.get_kv(f"gshop_chatonly:{oid}") == "1"
                if link and not chat_only:
                    secrets = [x.strip() for x in (fl.get("secrets") or "").splitlines() if x.strip()]
                    if not secrets or any(s != link for s in secrets) or fl.get("auto_delivery") != "on" or not f.amount:
                        fl["secrets"] = "\n".join([link] * 50)
                        fl["auto_delivery"] = "on"
                        if not f.amount or int(f.amount) < 5:
                            f.amount = 50
                        changed = True
                if not changed:
                    break
                client.acc.save_lot(f)
                changed_cnt += 1
                # проверить, не срезал ли FunPay secrets (для категорий без встроенной автовыдачи)
                if link and not chat_only:
                    try:
                        d2 = client.get_lot_dict(oid)
                        if fl.get("secrets") and (not d2.get("auto_delivery") or not d2.get("secrets")):
                            db.set_kv(f"gshop_chatonly:{oid}", "1")
                    except Exception:
                        pass
                break
            except Exception as exc:
                msg = str(exc)
                if "429" in msg:
                    print(f"[{idx}] 429 — пауза 90 сек", flush=True)
                    time.sleep(90)
                elif "Заполните все поля" in msg:
                    try:
                        print(f"[{idx}] ERR {oid}: {exc.args[0].text[:220]}", flush=True)
                    except Exception:
                        print(f"[{idx}] ERR {oid}: {msg[:150]}", flush=True)
                    errors += 1
                    break
                else:
                    print(f"[{idx}] retry {oid}: {msg[:100]}", flush=True)
                    time.sleep(4)
        if idx % 20 == 0:
            print(f"[{idx}/{len(lots)}] обновлено={changed_cnt} ошибок={errors}", flush=True)
        time.sleep(1.1)
    gshop.LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"ГОТОВО: обновлено {changed_cnt}, ошибок {errors} из {len(lots)}", flush=True)


if __name__ == "__main__":
    main()
