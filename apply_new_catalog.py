#!/usr/bin/env python3
"""Применяет новый каталог ко всем живым лотам: название с «⚡ АВТОВЫДАЧА», подробное описание,
новый payment_msg, ссылка на telegra.ph/резерв и авто-выдача."""
from __future__ import annotations

import json
import logging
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


def main():
    logging.disable(logging.CRITICAL)
    db.init_db()
    cat = gshop.load_catalog()
    by_offer = {str(x["funpay_offer_id"]): x for x in cat if x.get("funpay_offer_id")}
    pages = json.loads((BASE / "telegraph_pages.json").read_text(encoding="utf-8")) if (BASE / "telegraph_pages.json").exists() else {}
    links = gshop.load_links()
    client = FunPayClient(); client.connect()
    lots = [l for l in client.get_my_lots() if str(l["id"]) != str(config.LOT_ID)]
    print("Лотов:", len(lots), flush=True)
    done = 0
    errors = 0
    for idx, lot in enumerate(lots, 1):
        oid = str(lot["id"])
        item = by_offer.get(oid) or gshop.find_item(lot.get("title") or "")
        if not item:
            print(f"[{idx}] SKIP {oid}: нет в каталоге ({lot.get('title','')[:50]})", flush=True)
            continue
        tries = 0
        while tries < 8:
            tries += 1
            try:
                f = client._get_lot_fields(int(oid))
                fl = f.fields
                f.title_ru = item["title"]
                f.description_ru = item["description"]
                fl["fields[payment_msg][ru]"] = gshop.PAYMENT_MSG
                if (fl.get("fields[desc][en]") or "").strip():
                    fl["fields[payment_msg][en]"] = EN_PAY
                link = (pages.get(oid) or {}).get("url") or links.get(oid, "")
                if not link:
                    link = links.get(str(item.get("funpay_offer_id") or ""), "")
                if link:
                    links[oid] = link
                chat_only = db.get_kv(f"gshop_chatonly:{oid}") == "1"
                if link and not chat_only:
                    fl["secrets"] = "\n".join([link] * 50)
                    fl["auto_delivery"] = "on"
                    if not f.amount or int(f.amount) < 5:
                        f.amount = 50
                if not f.active:
                    f.active = True
                client.acc.save_lot(f)
                done += 1
                if link and not chat_only:
                    try:
                        d2 = client.get_lot_dict(oid)
                        if not d2.get("auto_delivery") or not d2.get("secrets"):
                            db.set_kv(f"gshop_chatonly:{oid}", "1")
                    except Exception:
                        pass
                break
            except Exception as exc:
                msg = str(exc)
                if "Слишком много товаров" in msg or "429" in msg:
                    print(f"[{idx}] {oid}: лимит FunPay — ждём 120 сек (попытка {tries})", flush=True)
                    time.sleep(120)
                elif "Заполните все поля" in msg:
                    try:
                        print(f"[{idx}] ERR {oid}: {exc.args[0].text[:220]}", flush=True)
                    except Exception:
                        print(f"[{idx}] ERR {oid}: {msg[:150]}", flush=True)
                    errors += 1
                    break
                else:
                    print(f"[{idx}] retry {oid}: {msg[:100]}", flush=True)
                    time.sleep(5)
        if idx % 10 == 0:
            print(f"[{idx}/{len(lots)}] обновлено={done} ошибок={errors}", flush=True)
            gshop.LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
        time.sleep(1.0)
    gshop.LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"ГОТОВО: обновлено {done}, ошибок {errors} из {len(lots)}", flush=True)


if __name__ == "__main__":
    main()
