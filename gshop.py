"""GufeShop: цифровые лоты FunPay — заказы, отзывы, бонусы, автопополнение и синхронизация.

Работает вместе с основным CPM-ботом (funpay-bot):
  * ловит заказы GufeShop по названию лота из gufe_catalog.json;
  * пишет покупателю, что он купил, и желает «Приходите ещё!»;
  * после отзыва сам отвечает на отзыв и отправляет GufeShop Bonus Pack;
  * следит, чтобы названия/описания/автовыдача всех 142 лотов не откатывались;
  * пополняет автовыдачу (secrets) и наличие цифровых лотов.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

import config
import db
import notifier

log = logging.getLogger("gshop")
_lock = threading.RLock()

BASE_DIR = Path(__file__).resolve().parent
CATALOG_FILE = BASE_DIR / "gufe_catalog.json"
LINKS_FILE = BASE_DIR / "gshop_links.json"
BONUS_URL = "https://raw.githubusercontent.com/roikovgafurcon3-lab/funpay-bot/main/assets/gufe_bonus_pack.zip"
PAYMENT_MSG = (
    "✅ Спасибо за покупку! Ссылка на товар — в сообщении выше. "
    "🎁 Бонус за отзыв (GufeShop Bonus Pack — реальные аватарки) придёт в этот чат автоматически после отзыва. "
    "🏷 GufeShop — цифровые товары с автовыдачей 24/7. Приходите ещё!"
)
NY_TEXT = (
    "⁡⁡⁡🌲 Поздравляю Вас с наступающим Новым Годом! 🌲\n\n"
    "🌟 Помогите мне осуществить мою новогоднюю мечту и набрать 500 отзывов до конца года!\n"
    "🙏 Заранее благодарю за Ваше время и поддержку!"
)


def load_catalog() -> list[dict]:
    if not CATALOG_FILE.exists():
        return []
    try:
        return json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        log.warning("Не удалось прочитать каталог GufeShop: %s", exc)
        return []


def load_links() -> dict[str, str]:
    if not LINKS_FILE.exists():
        return {}
    try:
        return json.loads(LINKS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _norm(s: str) -> str:
    return " ".join(str(s or "").split()).strip().lower()


_CATALOG: list[dict] | None = None
_BY_TITLE: dict[str, dict] | None = None
_BY_OFFER: dict[str, dict] | None = None


def _index():
    global _CATALOG, _BY_TITLE, _BY_OFFER
    if _CATALOG is None:
        _CATALOG = load_catalog()
        _BY_TITLE = {}
        _BY_OFFER = {}
        for item in _CATALOG:
            if item.get("title"):
                _BY_TITLE[_norm(item["title"])] = item
            if item.get("funpay_offer_id"):
                _BY_OFFER[str(item["funpay_offer_id"])] = item
    return _CATALOG, _BY_TITLE, _BY_OFFER


def find_item_by_title(title: str) -> dict | None:
    _, by_title, _ = _index()
    import re as _re
    t = _norm(title)
    if not t:
        return None
    t = _re.sub(r"\s*\|\s*⚡?\s*автовыдача.*$", "", t)
    t = _re.sub(r",\s*(прочее|услуги|гайды|обучение|шаблоны|моды|обои|ресурс-паки|аккаунты|дизайн|оформление)\s*$", "", t)
    if t in by_title:
        return by_title[t]
    # сравнение без суффикса «⚡ АВТОВЫДАЧА» у каталога
    for k, item in by_title.items():
        kb = _re.sub(r"\s*\|\s*⚡?\s*автовыдача.*$", "", k)
        if kb == t or (len(kb) > 10 and (t.startswith(kb) or kb.startswith(t.split(",")[0].strip()))):
            return item
    # FunPay может обрезать название или добавить категорию
    for k, item in by_title.items():
        if len(k) > 12 and (t.startswith(k) or k.startswith(t) or k in t):
            return item
    return None


def find_item(id_or_offer: str) -> dict | None:
    _, _, by_offer = _index()
    key = str(id_or_offer).strip().lstrip("#")
    if key in by_offer:
        return by_offer[key]
    for item in _index()[0]:
        if str(item.get("id")) == key:
            return item
    # поиск по части названия
    q = _norm(key)
    for item in _index()[0]:
        if q and q in _norm(item.get("title")):
            return item
    return None


def gshop_lots() -> list[dict]:
    return [x for x in _index()[0] if x.get("funpay_offer_id")]


# ===== сообщения покупателям =====

def _order_message(item: dict, order_id: str, buyer: str) -> str:
    title = item.get("title") or "цифровой товар GufeShop"
    link = load_links().get(str(item.get("funpay_offer_id") or ""), "")
    link_line = (f"🔗 Скачать архив: {link}\n" if link else "")
    return (
        f"✅ Заказ #{order_id} выполнен!\n\n"
        f"🛍 Вы купили: {title}\n"
        f"📦 Что входит: файлы и материалы согласно описанию лота + инструкция guide.md/README.\n"
        f"{link_line}"
        f"⚡ Ссылка также приходит в чат автоматически (автовыдача FunPay / бот 24/7).\n"
        f"⚙️ Скачайте архив, распакуйте и следуйте инструкции — займёт 5–15 минут.\n"
        f"💬 Если ссылка не пришла или что-то не открывается — напишите в чат, поможем.\n\n"
        f"🎁 За отзыв — бонус-пак реальных аватарок придёт сюда автоматически.\n"
        f"🏷 GufeShop — цифровые товары с автовыдачей 24/7.\n"
        f"Спасибо за покупку! Приходите ещё! 🙌"
    ).replace("обонов", "обоев")


def _bonus_message(item: dict, order_id: str, buyer: str) -> str:
    title = item.get("title") if item else "цифровой товар GufeShop"
    return (
        f"🎁 Спасибо за отзыв! Ваш бонус — паки аватарок:\n\n"
        f"🛍 Вы покупали: {title} (заказ #{order_id})\n"
        f"🔗 ПАК 18К АВАТАРОК: https://disk.yandex.ru/d/Ng-z47cIsSkDrg\n"
        f"🔗 БОЛЕЕ 29К АВАТАРОК В СТИЛЕ АНИМЕ: https://t.me/anmroom\n"
        f"⚙️ Переходите по ссылкам и выбирайте аватарки — всё готово к использованию.\n\n"
        f"🏷 GufeShop — цифровые товары с автовыдачей 24/7.\n"
        f"Приходите ещё! Будем рады видеть вас снова! 🙌"
    )


def _review_reply() -> str:
    fn = BASE_DIR / "review_reply_gshop.txt"
    if fn.exists():
        return fn.read_text(encoding="utf-8").strip()
    return "✨ Спасибо за отзыв! Рады, что всё понравилось. 🏷 GufeShop — приходите ещё!"


# ===== заказы =====

def handle_new_order(client, ev) -> bool:
    """Если заказ относится к GufeShop — обрабатывает и возвращает True."""
    item = find_item_by_title(getattr(ev, "title", "") or "")
    if item is None:
        # иногда в событии нет названия — уточняем по заказу
        try:
            info = client.order_info(ev.order_id)
        except Exception:
            info = {}
        item = find_item_by_title(info.get("title") or "")
        if item is None:
            return False
    order_id = str(ev.order_id)
    is_new = db.gshop_add_order(order_id, ev.buyer, item["title"], item.get("funpay_offer_id", ""), ev.price)
    if not is_new:
        log.info("GufeShop: заказ #%s уже обработан", order_id)
        return True

    try:
        ok = client.send_to_buyer(ev.buyer, _order_message(item, order_id, ev.buyer))
    except Exception as exc:
        log.warning("GufeShop: не удалось отправить сообщение покупателю %s: %s", ev.buyer, exc)
        ok = False
    log.info("GufeShop: заказ #%s (%s) — %s | сообщение: %s", order_id, ev.buyer, item["title"], ok)
    notifier.send(
        f"🛒 Покупка GufeShop\n"
        f"Заказ: #{order_id}\nПокупатель: {ev.buyer}\n"
        f"Товар: {item['title']}\nСумма: {ev.price:.2f}₽\n"
        f"Сообщение покупателю: {'отправлено ✅' if ok else 'не отправлено ⚠️'}"
    )
    return True


def scan_orders(client, announce: bool = True) -> int:
    """Находит заказы GufeShop в списке продаж и регистрирует их."""
    try:
        orders = client.recent_orders()
    except Exception as exc:
        log.warning("GufeShop: не удалось получить заказы: %s", exc)
        return 0
    baseline = db.review_baseline_at()
    found = 0
    for ev in orders:
        item = find_item_by_title(getattr(ev, "title", "") or "")
        if item is None:
            continue
        if db.gshop_get_order(ev.order_id):
            continue
        # старые заказы (до запуска) не спамим бонусами
        old = False
        try:
            from delivery import _order_epoch
            epoch = _order_epoch(ev)
            if epoch is not None and baseline > 0 and epoch < baseline:
                old = True
        except Exception:
            pass
        if old:
            db.gshop_add_order(ev.order_id, ev.buyer, item["title"], item.get("funpay_offer_id", ""), ev.price)
            db.gshop_mark_reply(ev.order_id)
            db.gshop_mark_bonus(ev.order_id, 0, "")
            found += 1
            continue
        if announce:
            if handle_new_order(client, ev):
                found += 1
        else:
            db.gshop_add_order(ev.order_id, ev.buyer, item["title"], item.get("funpay_offer_id", ""), ev.price)
            found += 1
    return found


def process_reviews(client) -> int:
    """Ответ продавца на отзыв + автоматическая выдача бонуса GufeShop Bonus Pack."""
    done = 0
    for row in db.gshop_pending_reviews(limit=40):
        order_id = row["order_id"]
        try:
            info = client.order_info(order_id)
        except Exception as exc:
            log.debug("GufeShop: отзыв #%s пока не проверить: %s", order_id, exc)
            continue
        if not info.get("has_review"):
            # заказ подтверждён (CLOSED), отзыва ещё нет — один раз шлём новогоднюю просьбу
            if (info.get("status") or "").upper() == "CLOSED" and not db.get_kv(f"ny_sent:{order_id}"):
                try:
                    if client.send_to_buyer(info.get("buyer") or row.get("buyer") or "", NY_TEXT):
                        db.set_kv(f"ny_sent:{order_id}", "1")
                        log.info("GufeShop: заказ #%s — отправлено новогоднее сообщение", order_id)
                except Exception as exc:
                    log.warning("GufeShop: новогоднее #%s: %s", order_id, exc)
            continue
        stars = int(info.get("review_stars") or 0)
        rtext = info.get("review_text") or ""
        buyer = info.get("buyer") or row.get("buyer") or ""
        item = find_item_by_title(row.get("title") or "") or find_item(row.get("offer_id") or "")

        # 1) Ответ продавца (без просьбы про ПК — только вежливость!)
        if not row.get("reply_sent"):
            if info.get("review_reply"):
                db.gshop_mark_reply(order_id)
            else:
                try:
                    ok = client.reply_review(order_id, _review_reply())
                    if ok:
                        db.gshop_mark_reply(order_id)
                        log.info("GufeShop: ответ на отзыв #%s опубликован", order_id)
                except Exception as exc:
                    log.warning("GufeShop: ответ на отзыв #%s не отправлен: %s", order_id, exc)

        # 2) Бонус в чат
        if not row.get("bonus_sent"):
            try:
                ok = client.send_to_buyer(buyer, _bonus_message(item, order_id, buyer))
            except Exception as exc:
                log.warning("GufeShop: бонус #%s не отправлен: %s", order_id, exc)
                ok = False
            if ok:
                db.gshop_mark_bonus(order_id, stars, rtext)
                done += 1
                log.info("GufeShop: бонус за отзыв #%s (%s★) выдан", order_id, stars)
                notifier.send(
                    f"🎁 Отзыв GufeShop\nЗаказ: #{order_id}\nПокупатель: {buyer}\n"
                    f"Товар: {row.get('title')}\nОценка: {stars}★\n"
                    f"Отзыв: {rtext or '—'}\nБонус (GufeShop Bonus Pack) выдан автоматически ✅"
                )
    return done


# ===== автопополнение и синхронизация лотов =====

def sync_lot_item(client, item: dict, links: dict[str, str]) -> str:
    """Приводит один цифровой лот к каталогу; пополняет автовыдачу при нехватке."""
    offer_id = str(item.get("funpay_offer_id") or "")
    if not offer_id:
        return "нет offer_id"
    lot = client.get_lot_dict(offer_id)
    changes: list[str] = []
    title = item.get("title") or ""
    desc = item.get("description") or ""
    link = links.get(offer_id) or ""
    chat_only = db.get_kv(f"gshop_chatonly:{offer_id}") == "1"

    title_ok = lot["title"] == title
    desc_ok = lot["description"] == desc
    secrets = list(lot.get("secrets") or [])
    auto = bool(lot.get("auto_delivery"))
    amount = int(lot.get("amount") or 0)
    active = bool(lot.get("active"))
    payment_ok = (lot.get("payment_msg") or "").strip() == PAYMENT_MSG

    if chat_only:
        delivery_ok = True
    else:
        delivery_ok = bool(secrets) and auto and amount >= 5
    need = not (title_ok and desc_ok and delivery_ok and active and payment_ok)
    if not need:
        return "ok"
    if not title_ok:
        changes.append("название")
    if not desc_ok:
        changes.append("описание")
    trying_secrets = False
    if not chat_only and not delivery_ok:
        if not secrets or not auto:
            if link:
                secrets = [link] * 50
                trying_secrets = True
                changes.append("автовыдача (secrets)")
            else:
                changes.append("НЕТ ссылки")
        if amount < 5:
            amount = 50
            changes.append("наличие→50")
    if not active:
        changes.append("активирован")
    if not payment_ok:
        changes.append("сообщение после оплаты")

    client.save_lot_dict(
        offer_id,
        title=title,
        description=desc,
        amount=amount if not chat_only else None,
        active=True,
        secrets=secrets if not chat_only else None,
        auto_delivery=(bool(secrets) if not chat_only else None),
        payment_msg=PAYMENT_MSG,
    )
    if trying_secrets:
        try:
            after = client.get_lot_dict(offer_id)
            if not after.get("auto_delivery") or not after.get("secrets"):
                db.set_kv(f"gshop_chatonly:{offer_id}", "1")
                changes.append("чат-выдача (FunPay не поддерживает автовыдачу в этой категории)")
        except Exception:
            pass
    return ", ".join(changes)


def sync_batch(client, limit: int = 12) -> str:
    """Проверяет и чинит до `limit` цифровых лотов за один проход (чтобы не спамить FunPay)."""
    lots = gshop_lots()
    if not lots:
        return "каталог GufeShop пуст"
    links = load_links()
    try:
        idx = int(db.get_kv("gshop_sync_idx") or 0)
    except ValueError:
        idx = 0
    idx %= len(lots)
    repaired: list[str] = []
    errors = 0
    checked = 0
    for k in range(min(limit, len(lots))):
        item = lots[(idx + k) % len(lots)]
        try:
            res = sync_lot_item(client, item, links)
            checked += 1
            if res != "ok":
                repaired.append(f"#{item.get('id')} {item.get('title','')[:35]} — {res}")
        except Exception as exc:
            errors += 1
            log.warning("GufeShop: ошибка синхронизации лота %s: %s", item.get("funpay_offer_id"), exc)
        time.sleep(0.25)
    db.set_kv("gshop_sync_idx", str((idx + limit) % len(lots)))
    msg = f"GufeShop sync: проверено {checked}, исправлено {len(repaired)}, ошибок {errors}"
    if repaired:
        log.info("%s | %s", msg, "; ".join(repaired[:5]))
    return msg


def restock_all(client) -> str:
    """Проверяет все цифровые лоты и пополняет автовыдачу/наличие."""
    links = load_links()
    fixed = 0
    errors = 0
    for item in gshop_lots():
        try:
            res = sync_lot_item(client, item, links)
            if res != "ok":
                fixed += 1
                log.info("GufeShop restock #%s: %s", item.get("id"), res)
        except Exception as exc:
            errors += 1
            log.warning("GufeShop restock %s: %s", item.get("funpay_offer_id"), exc)
        time.sleep(0.25)
    return f"🔄 Автопополнение GufeShop: исправлено {fixed}, ошибок {errors}, всего лотов {len(gshop_lots())}"


def stock_lines() -> str:
    cat = _index()[0]
    gs = db.gshop_stats()
    return (
        f"🛍 GufeShop: лотов в каталоге с FunPay: {len(gshop_lots())} / {len(cat)}\n"
        f"• Заказов GufeShop: {gs['orders']} на {gs['sum']:.2f}₽\n"
        f"• Отзывов обработано: {gs['bonuses']}, ответов: {gs['replies']}\n"
        f"• Бонус-пак: {BONUS_URL}"
    )


# ===== автоимпорт склада из файлов (чтобы товары не заканчивались) =====

def _stock_file_rows(filename: str) -> list[tuple[str, str, str]]:
    from import_stock import parse_line
    path = BASE_DIR / filename
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        parsed = parse_line(line.strip())
        if parsed is not None:
            rows.append(parsed)
    return rows


def _stock_hash(rows: list[tuple[str, str, str]]) -> str:
    import hashlib
    h = hashlib.sha256()
    for login, password, extra in rows:
        h.update(f"{login}:{password}:{extra}\n".encode("utf-8"))
    return h.hexdigest()


def sync_stock_from_files(force: bool = False) -> str:
    """Файлы accounts_new.txt / bonus.txt — источник правды для склада.

    Если содержимое файла изменилось (или force=True), склад этого типа
    полностью заменяется аккаунтами из файла (старые удаляются).
    """
    out = []
    for kind, filename in (("main", "accounts_new.txt"), ("bonus", "bonus.txt")):
        rows = _stock_file_rows(filename)
        if not rows:
            continue
        digest = _stock_hash(rows)
        kv_key = f"stock_file_hash:{kind}"
        if not force and db.get_kv(kv_key) == digest:
            continue
        db.clear_accounts(kind)
        added = db.add_accounts(rows, kind=kind)
        db.set_kv(kv_key, digest)
        out.append(f"{filename}: склад {kind} заменён, загружено {added}")
        notifier.send(f"♻️ Склад {kind} обновлён из {filename}: {added} аккаунтов")
    return "; ".join(out) if out else "склад актуален"


def auto_import_stock() -> str:
    """Синхронизирует склад с txt-файлами; при нехватке — добирает из них."""
    out = []
    synced = sync_stock_from_files(force=False)
    if synced != "склад актуален":
        out.append(synced)
    for kind, filename in (("main", "accounts_new.txt"), ("bonus", "bonus.txt")):
        free = db.free_count(kind)
        if free > 5:
            continue
        rows = _stock_file_rows(filename)
        if not rows:
            notifier.send(f"⚠️ Склад {kind} пуст, а файл {filename} не найден/пуст — пополни вручную.")
            continue
        added = db.add_accounts(rows, kind=kind)
        if added:
            out.append(f"{filename}: +{added} ({kind})")
            notifier.send(f"♻️ Автопополнение склада {kind}: добавлено {added} из {filename}")
    return "; ".join(out) if out else "склад в норме"


def create_lot_from_catalog(client, item: dict, template_id: str = "") -> str:
    """Создаёт новый лот FunPay из товара каталога (по шаблону существующего лота)."""
    title = item.get("title") or ""
    desc = item.get("description") or ""
    if not title or not desc:
        return "❌ У товара нет названия/описания"
    old_offer = str(item.get("funpay_offer_id") or "")
    link = load_links().get(old_offer) or ""
    if not link:
        return ("❌ Для этого товара ещё нет готового файла/ссылки. "
                "Выбери товар из уже выставленных (у него есть offer id и ссылка).")
    try:
        before = {str(x["id"]) for x in client.get_my_lots()}
    except Exception:
        before = set()
    tpl = str(template_id or "").strip()
    if not tpl:
        # ищем лот в той же подкатегории
        node = str(item.get("funpay_node_id") or "")
        try:
            for lot in client.get_my_lots():
                if node and str(lot.get("subcategory_id")) == node:
                    tpl = str(lot["id"])
                    break
            if not tpl:
                lots = gshop_lots()
                tpl = str((lots[0] if lots else {}).get("funpay_offer_id") or "")
        except Exception:
            tpl = ""
    if not tpl:
        return "❌ Не найден лот-шаблон для создания"
    f = client._get_lot_fields(int(tpl))
    f.fields["offer_id"] = "0"
    f.title_ru = title
    f.description_ru = desc
    f.title_en = ""
    f.description_en = ""
    f.fields["fields[payment_msg][en]"] = ""
    f.price = float(item.get("launch_price_rub") or 1)
    f.amount = 50
    f.active = True
    f.fields["secrets"] = "\n".join([link] * 50)
    f.fields["auto_delivery"] = "on"
    f.fields["fields[payment_msg][ru]"] = PAYMENT_MSG
    client.acc.save_lot(f)
    # находим ID нового лота
    new_id = ""
    try:
        after = client.get_my_lots()
        for lot in after:
            if str(lot["id"]) not in before and (lot.get("title") or "")[:20] == title[:20]:
                new_id = str(lot["id"])
                break
    except Exception:
        pass
    if not new_id:
        return f"⚠️ Лот «{title}» отправлен на создание, но ID не определился — проверь /lots."
    # обновляем каталог и ссылки
    item["funpay_offer_id"] = new_id
    item["funpay_status"] = "выставлен"
    item["funpay_link"] = f"https://funpay.com/lots/offer?id={new_id}"
    catalog = load_catalog()
    for idx, x in enumerate(catalog):
        if str(x.get("id")) == str(item.get("id")):
            catalog[idx] = item
            break
    CATALOG_FILE.write_text(json.dumps(catalog, ensure_ascii=False, indent=1), encoding="utf-8")
    links = load_links()
    links[new_id] = link
    LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
    global _CATALOG, _BY_TITLE, _BY_OFFER
    _CATALOG = _BY_TITLE = _BY_OFFER = None
    return f"✅ Новый лот создан: {new_id}\n{title} — {f.price}₽\nhttps://funpay.com/lots/offer?id={new_id}"


# ===== авто-исправление любых лотов с «GufeShop ⚡ #номер» =====

_BAD_TITLE_RE = None


def _clean_title(raw: str) -> str:
    global _BAD_TITLE_RE
    if _BAD_TITLE_RE is None:
        import re as _re
        _BAD_TITLE_RE = _re.compile(r"(?:^|\s)(?:#|№)\s*\d+\b")
    import re as _re
    t = str(raw or "").strip()
    t = _re.sub(r"\s*\|.*$", "", t)
    t = t.replace("`", "").replace("⚡", " ")
    t = _re.sub(r"GufeShop", "", t, flags=_re.I)
    t = _BAD_TITLE_RE.sub(" ", t)
    t = _re.sub(r"\s{2,}", " ", t).strip(" —-–:•|")
    return t


def _clean_en(raw: str) -> str:
    import re as _re
    t = str(raw or "").strip()
    t = _re.sub(r"\s*\|.*$", "", t)
    t = _re.sub(r"GufeShop", "", t, flags=_re.I)
    t = t.replace("⚡", " ")
    t = _re.sub(r"(?:^|\s)(?:#|№)\s*\d+\b", " ", t)
    t = _re.sub(r"[А-Яа-яЁё]+", "", t)
    t = _re.sub(r"\s{2,}", " ", t).strip(" -–—:,")
    if len(t) < 40:
        base = t or "game guide, config and settings"
        t = f"Digital product: {base} — guide, files and instructions (RU)"
    return t[:90].rsplit(" ", 1)[0] if len(t) > 90 else t


def fix_bad_lots(client, limit: int = 8) -> str:
    """Находит лоты с «GufeShop»/«#номер» в названии и приводит их к каталогу (RU+EN)."""
    import re as _re
    cat = _index()[0]
    by_id = {str(x.get("id")): x for x in cat}
    try:
        lots = client.get_my_lots()
    except Exception as exc:
        return f"fix_bad_lots: не удалось получить лоты: {exc}"
    bad = []
    for lot in lots:
        oid = str(lot.get("id"))
        if config.LOT_ID and oid == str(config.LOT_ID):
            continue
        title = lot.get("title") or ""
        if "gufeshop" in title.lower() or _re.search(r"(?:^|\s)(?:#|№)\s*\d+", title):
            bad.append(lot)
    if not bad:
        return "fix_bad_lots: плохих названий нет"
    links = load_links()
    fixed = 0
    errors = 0
    for lot in bad[:limit]:
        oid = str(lot["id"])
        try:
            d = client.get_lot_dict(oid)
            title = d.get("title") or ""
            m = _re.search(r"#\s*(\d+)", title)
            item = by_id.get(str(int(m.group(1)))) if m else None
            new_title = item["title"] if item else _clean_title(title)
            new_desc = item["description"] if item else (d.get("description") or "")
            if "АВТОВЫДАЧА 24/7" not in (new_desc or "")[:250]:
                new_desc = "⚡⚡⚡ АВТОВЫДАЧА 24/7 — товар приходит сразу после оплаты! ⚡⚡⚡\n\n" + (new_desc or "")
            if not new_title or "GufeShop" in new_title:
                continue
            # ссылка на товар: от исходного лота каталога
            link = links.get(oid) or ""
            if not link and item:
                old_offer = str(item.get("funpay_offer_id") or "")
                link = links.get(old_offer, "")
            if link and oid not in links:
                links[oid] = link
            en_pay = ("Thank you for your purchase! Your download link is in the message above. "
                      "Review bonus (GufeShop Bonus Pack - real avatars) will arrive in this chat automatically after your review. "
                      "GufeShop - digital goods with 24/7 auto-delivery. Come again!")
            kwargs = dict(title=new_title, description=new_desc, active=True, payment_msg=PAYMENT_MSG,
                          title_en=_clean_en(d.get("title_en") or ""), payment_msg_en=en_pay)
            if len((d.get("description_en") or "").strip()) < 800:
                kwargs["description_en"] = (
                    "Digital product from GufeShop with 24/7 auto-delivery.\n\n"
                    "What you get (ZIP archive / files, the download link is sent to the chat automatically right after payment):\n"
                    "• Ready-to-use materials listed in the product title\n"
                    "• Step-by-step guide (guide.md / README) and quick-start checklist\n"
                    "• All files open on PC and mobile; no special skills required\n\n"
                    "How to use:\n1. Download and unzip the archive.\n2. Open guide.md and follow the steps.\n"
                    "3. Make a backup before changing system files.\n\n"
                    "Support: if the link does not arrive or a file will not open, message us in the deal chat and we will help.\n"
                    "Digital goods: refunds after the link is delivered are not provided — ask questions before purchase.\n\n"
                    "Review bonus: GufeShop Bonus Pack (real avatars) is sent to the chat automatically after your review.\n"
                    "GufeShop — digital goods with 24/7 auto-delivery. Come again!\n"
                    "Saving up for a computer — every penny helps! Thank you for your support!"
                )
            chat_only = db.get_kv(f"gshop_chatonly:{oid}") == "1"
            if link and not chat_only:
                kwargs["secrets"] = [link] * 50
                kwargs["auto_delivery"] = True
                if not d.get("amount") or int(d.get("amount") or 0) < 5:
                    kwargs["amount"] = 50
            client.save_lot_dict(oid, **kwargs)
            if link and not chat_only:
                try:
                    after = client.get_lot_dict(oid)
                    if not after.get("auto_delivery") or not after.get("secrets"):
                        db.set_kv(f"gshop_chatonly:{oid}", "1")
                except Exception:
                    pass
            fixed += 1
            log.info("fix_bad_lots: %s → %s", oid, new_title)
        except Exception as exc:
            errors += 1
            log.warning("fix_bad_lots %s: %s", oid, exc)
        time.sleep(0.4)
    if links:
        try:
            LINKS_FILE.write_text(json.dumps(links, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
    return f"fix_bad_lots: исправлено {fixed} из {len(bad)}, ошибок {errors}"
