#!/usr/bin/env python3
"""Проверка всех лотов GufeShop на FunPay: заголовки, описания, автовыдача, бонус-ссылки."""
from __future__ import annotations
import json, logging, re, time, sys
from pathlib import Path
import config
import db
from funpay_client import FunPayClient

BASE = Path(__file__).resolve().parent

def main():
    logging.basicConfig(level=logging.CRITICAL)
    cat = {str(x.get("funpay_offer_id")): x for x in json.loads((BASE/"gufe_catalog.json").read_text(encoding="utf-8")) if x.get("funpay_offer_id")}
    c = FunPayClient(); c.connect()
    all_lots = c.get_my_lots()
    errors = []
    bad_titles = [l for l in all_lots if str(l["id"]) != str(config.LOT_ID) and
                  ("gufeshop" in (l.get("title") or "").lower() or re.search(r"(?:^|\s)(?:#|№)\s*\d+", l.get("title") or ""))]
    print(f"Всего лотов: {len(all_lots)} | с GufeShop/#номером: {len(bad_titles)}")
    for l in bad_titles[:15]:
        errors.append((str(l["id"]), "bad title (all lots)", l.get("title")))
    lots = [l for l in all_lots if str(l["id"]) in cat]
    for i, l in enumerate(lots, 1):
        oid = str(l["id"]); item = cat[oid]
        try:
            d = c.get_lot_dict(oid)
            title = d["title"]; desc = d["description"]
            if "gufeshop" in title.lower() or re.search(r"(?:^|\s)(?:#|№)\s*\d+", title):
                errors.append((oid, "bad title", title))
            if "gufeshop" not in desc.lower():
                errors.append((oid, "no GufeShop in desc"))
            if "Приходите ещё" not in desc or "Коплю на компьютер" not in desc:
                errors.append((oid, "desc missing phrases"))
            chat_only = db.get_kv(f"gshop_chatonly:{oid}") == "1"
            if not chat_only:
                if not d["auto_delivery"] or not d["secrets"]:
                    errors.append((oid, "no autodelivery/secrets"))
                if int(d["amount"] or 0) < 1:
                    errors.append((oid, "amount=0"))
            if not d["active"]:
                errors.append((oid, "inactive"))
            if d["title"] != item["title"]:
                errors.append((oid, "title mismatch", d["title"][:50]))
            if i % 20 == 0:
                print(f"проверено {i}/{len(lots)}", flush=True)
        except Exception as e:
            errors.append((oid, "exc", str(e)[:100]))
        time.sleep(0.5)
    print(f"Итого лотов: {len(lots)}, ошибок: {len(errors)}")
    for e in errors[:40]:
        print("ERR", e)
    return 1 if errors else 0

if __name__ == "__main__":
    sys.exit(main())
