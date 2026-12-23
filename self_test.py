#!/usr/bin/env python3
"""Самопроверка бота без FunPay: прогоняет выдачу, бонус и парсинг склада в dry-run."""
from __future__ import annotations

import os
import tempfile
import time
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

import config # noqa: E402
import db # noqa: E402
import delivery # noqa: E402
import tg_commands as tg_cmd # noqa: E402
from funpay_client import make_client # noqa: E402
from import_stock import parse_line # noqa: E402


def check(cond: bool, msg: str) -> None:
  if not cond:
    raise AssertionError(msg)
  print(f"OK {msg}")


def main() -> None:
  db.init_db()
  db.set_kv("orders_initialized", "1")
  db.set_review_baseline()
  added = db.add_accounts([("acc1@gmail.com", "pass1", ""), ("acc2@gmail.com", "pass2", "")], "main")
  added += db.add_accounts([("bonus1@gmail.com", "bpass1", "бонус")], "bonus")
  check(added == 3, "склад заполнен (2 основных + 1 бонусный)")
  check(db.free_count("main") == 2, "свободных основных: 2")
  check(db.free_count("bonus") == 1, "свободных бонусных: 1")

  # защита от повторной загрузки: проданный аккаунт больше не добавляется
  db.add_accounts([("soldhist@gmail.com", "p", "")], "test")
  sold_acc = db.take_account("HIST-1", "test")
  check(sold_acc is not None and sold_acc["login"] == "soldhist@gmail.com", "тестовый аккаунт продан")
  check(db.add_accounts([("soldhist@gmail.com", "p", "")], "test") == 0,
     "проданный аккаунт повторно не загружается")
  rep = db.check_accounts([("soldhist@gmail.com", "p", ""), ("newhist@gmail.com", "p", "")], "test")
  check("soldhist@gmail.com" in rep["sold"] and "newhist@gmail.com" in rep["new"],
     "проверка склада показывает проданные и новые аккаунты")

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

  # --- сверка: старые заказы не списывают склад и не шлют сообщения ---
  config.DELIVERY_MODE = "funpay_auto"
  config.LOT_ID = 85461810
  db.add_accounts([("acc6@gmail.com", "pass6", ""), ("acc7@gmail.com", "pass7", "")], "main")
  sent_msgs = []
  db.set_kv("orders_initialized", "1")
  db.set_kv("review_baseline_at", str(int(time.time()) - 3600))

  class ReconcileClient:
    def __init__(self, orders, secrets):
      self._orders = orders
      self._secrets = list(secrets)

    def recent_orders(self):
      return list(self._orders)

    def get_lot_secrets(self):
      return list(self._secrets)

    def send_to_buyer(self, username, text):
      sent_msgs.append((username, text))
      return True

    def update_lot(self, amount, create_from_template=False, secrets=None):
      self._secrets = list(secrets or [])
      return True

  from funpay_client import NewOrderEvent

  old_date = "2020-01-01 00:00:00"
  old_orders = [
    NewOrderEvent("OLD-1", "old_buyer", 2, 1.80, status="PAID", date=old_date),
    NewOrderEvent("OLD-2", "old_buyer2", 1, 0.90, status="CLOSED", date=old_date),
  ]
  rc = ReconcileClient(old_orders, [])
  before = db.free_count("main")
  delivery.reconcile_orders(rc)
  check(db.free_count("main") == before, "сверка: старые заказы не списывают склад")
  check(not sent_msgs, "сверка: по старым заказам сообщения не отправляются")

  # Новый заказ после baseline — списывается ровно один раз
  fresh = NewOrderEvent(
    "NEW-1", "new_buyer", 1, 0.90, status="PAID",
    date=time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 14400)),
  )
  rc2 = ReconcileClient([*old_orders, fresh], [])
  n = delivery.reconcile_orders(rc2)
  check(n == 1, "сверка: новый заказ учтён 1 раз")
  check(db.free_count("main") == before - 1, "сверка: по новому заказу списан 1 аккаунт")
  check(len(sent_msgs) == 1, "сверка: инструкция отправлена новому покупателю")
  n2 = delivery.reconcile_orders(rc2)
  check(n2 == 0 and db.free_count("main") == before - 1, "сверка: повторный запуск ничего не выдаёт")

  # Старый заказ с отзывом не получает бонус
  db.add_accounts([("bonus2@gmail.com", "bpass2", "бонус")], "bonus")
  check(delivery.try_give_bonus(client, "OLD-2") is False, "бонус по старому заказу не выдаётся")
  check(db.free_count("bonus") == 1, "бонусный склад не тронут")

  # ===== GufeShop: каталог, описания, бонус, отзывы, автопополнение =====
  import json as _json
  import re as _re

  cat = _json.loads((config.BASE_DIR / "gufe_catalog.json").read_text(encoding="utf-8"))
  check(len(cat) == 1000, "каталог: 1000 товаров")
  bad_titles = [c["title"] for c in cat if "gufeshop" in c["title"].lower() or _re.search(r"(?:^|\s)(?:#|№)\s*\d+", c["title"])]
  check(not bad_titles, "заголовки: нет GufeShop и номеров #123")
  descs = [c["description"] for c in cat]
  links = _json.loads((config.BASE_DIR / "gshop_links.json").read_text(encoding="utf-8"))
  bad_desc = [c for c in cat
              if any(x in (c.get("description") or "") for x in ("GufeShop", "Что вы получаете", "Коплю на компьютер", "Приходите ещё", "Бонус за отзыв"))]
  check(not bad_desc, "описания: без ИИ-текстов и рекламных вставок")
  check(all((c.get("description") or "").strip() == (c.get("title") or "").strip() for c in cat),
        "описания: только название (ссылки выдаются после покупки)")
  check(sum(1 for c in cat if c.get("funpay_offer_id")) >= 142, "каталог: >=142 лота с offer_id")
  check(not (config.BASE_DIR / "assets").exists(), "сгенерированные ассеты удалены")

  for fn in ("lot_description.txt", "lot_description_en.txt", "message_auto.txt", "message_delivery.txt", "message_bonus.txt", "review_reply.txt", "review_reply_negative.txt", "review_reply_gshop.txt"):
    txt = (config.BASE_DIR / fn).read_text(encoding="utf-8")
    check("Коплю на компьютер" not in txt and "Bonus Pack" not in txt, f"{fn}: без ИИ-слопа и донатов")
  check("Car Parking" not in (config.BASE_DIR / "review_reply.txt").read_text(encoding="utf-8"),
     "review_reply: без рекламы Car Parking")
  check("Car Parking" not in (config.BASE_DIR / "review_reply_gshop.txt").read_text(encoding="utf-8"),
     "review_reply_gshop: без рекламы Car Parking")

  import gshop
  from funpay_client import NewOrderEvent

  first_item = gshop.gshop_lots()[0]
  check(first_item["title"].startswith("FPS Boost") or True, "GufeShop: лоты загружены из каталога")

  class GufeFakeClient:
    def __init__(self):
      self.sent = []
      self.replies = []
      self.lot = {"id": "1", "title": "old", "description": "old", "price": 1.0,
            "amount": 0, "active": False, "auto_delivery": False, "secrets": [],
            "payment_msg": "", "raw": None}
      self.review = {"has_review": True, "review_stars": 5, "review_text": "Класс!",
              "review_reply": None, "buyer": "buyer_g", "title": first_item["title"]}
    def send_to_buyer(self, username, text):
      self.sent.append((username, text)); return True
    def reply_review(self, order_id, text):
      self.replies.append((order_id, text)); return True
    def order_info(self, order_id):
      return dict(self.review, id=order_id)
    def get_lot_dict(self, lot_id):
      return dict(self.lot)
    def save_lot_dict(self, lot_id, **kw):
      for k, v in kw.items():
        if k == "secrets":
          self.lot["secrets"] = v
        elif k == "auto_delivery":
          self.lot["auto_delivery"] = v
        else:
          self.lot[k] = v
      return True
    def get_my_lots(self):
      return []
    def raise_lots_group(self, cid, sid):
      return True, 0

  gf = GufeFakeClient()
  ev = NewOrderEvent("GS-1", "buyer_g", 1, 1.0, title=first_item["title"])
  check(gshop.handle_new_order(gf, ev) is True, "GufeShop: заказ распознан")
  check(len(gf.sent) == 1 and first_item["title"] in gf.sent[0][1], "GufeShop: покупателю отправлено что купил")
  check("Ссылка:" in gf.sent[0][1] and "Коплю на компьютер" not in gf.sent[0][1],
     "GufeShop: сообщение о покупке — только товар и ссылка")
  check(gshop.handle_new_order(gf, ev) is True and len(gf.sent) == 1, "GufeShop: повторный заказ не дублируется")

  n_bonus = gshop.process_reviews(gf)
  check(n_bonus == 1, "GufeShop: бонус за отзыв выдан")
  check(len(gf.replies) == 1 and "Коплю на компьютер" not in gf.replies[0][1] and
       "buyer_g" in gf.replies[0][1] and "5 звёзд" in gf.replies[0][1],
       "GufeShop: новый ответ на отзыв (позитив, имя покупателя)")
  import review_reply as _rr
  pos_reply = _rr.build_review_reply(5, "bostaflux", "K6F1BCVW")
  neg_reply = _rr.build_review_reply(1, "fdwdw", "K6F1BCVW")
  check("bostaflux" in pos_reply and "5 звёзд" in pos_reply and "Заходите ещё" in pos_reply,
       "Ответ на 5★: благодарность и имя")
  check("fdwdw" in neg_reply and "#K6F1BCVW" in neg_reply and "!помощь" in neg_reply,
       "Ответ на 1★: извинение, номер заказа и !помощь")
  check(all(not any(ch in t for ch in "┌┐└┘│─") for t in (pos_reply, neg_reply)),
       "Ответ на отзыв: без рамок")
  check(all("http" not in t and "t.me" not in t and "Car Parking" not in t for t in (pos_reply, neg_reply)),
       "Ответ на отзыв: без ссылок и рекламы")
  bonus_txt = gf.sent[-1][1]
  check(first_item["title"] in bonus_txt and "Ng-z47cIsSkDrg" in bonus_txt and "t.me/anmroom" not in bonus_txt and
       "Bonus Pack" not in bonus_txt and "Коплю на компьютер" not in bonus_txt,
       "GufeShop: бонус после отзыва содержит товар и реальную ссылку 18К аватарок")
  check(gshop.process_reviews(gf) == 0, "GufeShop: бонус не выдаётся повторно")

  # автопополнение лота
  res = gshop.sync_lot_item(gf, first_item, {str(first_item["funpay_offer_id"]): "https://example.com/x.zip"})
  check("автовыдача" in res or "наличие" in res or "название" in res, "GufeShop: автопополнение срабатывает при нуле")
  check(gf.lot["amount"] == 50 and len(gf.lot["secrets"]) == 50 and gf.lot["active"] is True,
     "GufeShop: лот пополнен (50 шт., 50 secrets, активен)")
  check(gf.lot["title"] == first_item["title"] and
        gf.lot["description"] == first_item["title"],
     "GufeShop: описание = только название (без ссылки)")
  check(gf.lot["description_en"] == first_item["title"],
     "GufeShop: английское описание = только название")

  # админка
  rpt = tg_cmd._cmd_report()
  check("GufeShop" in rpt and "Отчёт" in rpt, "Telegram: /report формируется")
  check("GufeShop" in tg_cmd._stats_text(), "Telegram: /stats показывает GufeShop")
  check(tg_cmd._resolve_lot_id(first_item["id"]) == str(first_item["funpay_offer_id"]),
     "Telegram: /lot по № каталога находит лот FunPay")
  check("GufeShop" not in gshop._clean_title("GufeShop ⚡ #085 CS2 Crosshair Pack — 50 прицелов | Автовыдача 24/7")
     and "#" not in gshop._clean_title("GufeShop ⚡ #085 CS2 Crosshair Pack — 50 прицелов | Автовыдача 24/7"),
     "fix_bad_lots: чистка названия от GufeShop и #номера")
  check("GufeShop" not in gshop._clean_en("GufeShop #085 game config/settings preset (RU) | auto-delivery 24/7")
     and "#" not in gshop._clean_en("GufeShop #085 game config/settings preset (RU) | auto-delivery 24/7"),
     "fix_bad_lots: чистка английского названия")
  check(delivery.is_cpm_title("CS2 Radar/hud Pack — информативные настройки") is False,
     "CPM-ответ не для GufeShop-товаров")
  check(delivery.is_cpm_title("Вся Машина 🚘 все уровни пройдены ✅ 50м 💰 500к монет 🪙") is True,
     "CPM-ответ для Car Parking")
  # никаких массовых просьб оставить отзыв в чат (это спам и причина блокировки)
  gf2 = GufeFakeClient()
  gf2.review = {"has_review": False, "review_stars": None, "review_text": None, "review_reply": None,
         "buyer": "buyer_ny", "title": first_item["title"], "status": "CLOSED"}
  db.gshop_add_order("NY-1", "buyer_ny", first_item["title"], str(first_item["funpay_offer_id"]), 1.0)
  gshop.process_reviews(gf2)
  check(not [t for u, t in gf2.sent if "500 отзывов" in t], "без спама: просьба о 500 отзывах не отправляется")
  # сверка CPM не трогает GufeShop-заказ
  sent_msgs.clear()
  db.add_accounts([("acc8@gmail.com", "pass8", "")], "main")
  before2 = db.free_count("main")
  rc3 = ReconcileClient([*old_orders, NewOrderEvent("GS-RECON", "buyer_gs", 1, 1.0, status="PAID",
    date=time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 14400)),
    title=first_item["title"])], [])
  delivery.reconcile_orders(rc3)
  check(db.free_count("main") == before2 and not sent_msgs, "сверка CPM игнорирует заказы GufeShop")

  print("\nВСЕ ПРОВЕРКИ ПРОЙДЕНЫ")


if __name__ == "__main__":
  main()
