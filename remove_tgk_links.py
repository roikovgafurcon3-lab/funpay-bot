#!/usr/bin/env python3
"""Убирает ссылку на Telegram-канал t.me/anmroom из payment_msg и описаний всех лотов FunPay."""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path

import config
import gshop
from funpay_client import FunPayClient

EN_PAY = ("Thank you for your purchase! Your download link is in the message above. "
          "Review bonus (GufeShop Bonus Pack - real avatars) will arrive in this chat automatically after your review. "
          "GufeShop - digital goods with 24/7 auto-delivery. Come again!")

BAD_LINE = re.compile(r"[^\n]*anmroom[^\n]*\n?")


def clean_text(t: str) -> str:
    if not t or "anmroom" not in t:
        return t
    t = re.sub(r",?\s*и\s*29[КK]\s*аниме\s*[:\-—]?\s*https?://t\.me/anmroom\.?", ".", t)
    t = re.sub(r",?\s*29[КK]\s*аниме\s*[:\-—]?\s*https?://t\.me/anmroom\.?", "", t)
    t = re.sub(r",?\s*29[Kk]\s*anime(?:\s*avatars)?\s*[:\-—]?\s*https?://t\.me/anmroom\.?", "", t)
    t = re.sub(r"https?://t\.me/anmroom\S*", "", t)
    if "anmroom" in t:
        t = BAD_LINE.sub("", t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def main() -> None:
    logging.disable(logging.CRITICAL)
    client = FunPayClient()
    client.connect()
    lots = client.get_my_lots()
    print("Всего лотов:", len(lots), flush=True)
    changed = 0
    errors = 0
    disabled = 0
    for i, lot in enumerate(lots, 1):
        oid = str(lot["id"])
        title = lot.get("title") or ""
        need_disable = ("29К" in title or "29K" in title or "29k" in title) and "АВАТАРОК" in title.upper() and "АНИМЕ" in title.upper()
        for attempt in range(1, 4):
            try:
                f = client._get_lot_fields(int(oid))
                fl = f.fields
                dirty = False
                ru_pay = fl.get("fields[payment_msg][ru]") or ""
                en_pay = fl.get("fields[payment_msg][en]") or ""
                if "anmroom" in ru_pay:
                    fl["fields[payment_msg][ru]"] = gshop.PAYMENT_MSG
                    dirty = True
                if "anmroom" in en_pay:
                    fl["fields[payment_msg][en]"] = EN_PAY
                    dirty = True
                ru = f.description_ru or ""
                en = f.description_en or ""
                ru2, en2 = clean_text(ru), clean_text(en)
                if ru2 != ru:
                    f.description_ru = ru2
                    dirty = True
                if en2 != en:
                    f.description_en = en2
                    dirty = True
                if need_disable:
                    f.active = False
                    dirty = True
                    disabled += 1
                    print(f"[{i}/{len(lots)}] {oid}: лот с ТГК-каналом скрыт из продажи", flush=True)
                if dirty:
                    client.acc.save_lot(f)
                    changed += 1
                    print(f"[{i}/{len(lots)}] {oid}: очищено", flush=True)
                break
            except Exception as exc:
                if attempt == 3:
                    errors += 1
                    print(f"[{i}/{len(lots)}] {oid}: ERR {str(exc)[:140]}", flush=True)
                else:
                    time.sleep(3 * attempt)
        if i % 20 == 0:
            print(f"прогресс {i}/{len(lots)} | изменено {changed} | ошибок {errors}", flush=True)
        time.sleep(0.35)
    print(f"ГОТОВО: изменено {changed}, скрыто {disabled}, ошибок {errors}", flush=True)


if __name__ == "__main__":
    main()
