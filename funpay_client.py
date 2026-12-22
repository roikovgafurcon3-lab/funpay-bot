"""Клиент FunPay: реальный (через FunPayAPI) и тестовый (dry-run, без сети)."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

import config

log = logging.getLogger("funpay")
_THROTTLE_LOCK = threading.Lock()
_LAST_REQUEST_AT = 0.0
_RATE_BLOCK_UNTIL = 0.0
MIN_REQUEST_INTERVAL = 0.5  # сек между любыми запросами к FunPay (одна сессия)


def _throttle() -> None:
    """Глобальная пауза между запросами и ожидание после 429 (для всех потоков)."""
    global _LAST_REQUEST_AT, _RATE_BLOCK_UNTIL
    with _THROTTLE_LOCK:
        now = time.time()
        wait = max(_LAST_REQUEST_AT + MIN_REQUEST_INTERVAL, _RATE_BLOCK_UNTIL) - now
        if wait > 0:
            time.sleep(min(wait, 35))
        _LAST_REQUEST_AT = time.time()

try:
    from bs4 import BeautifulSoup
except Exception:  # bs4 ставится вместе с FunPayAPI
    BeautifulSoup = None  # type: ignore

import requests

try:
    from FunPayAPI import Account, Runner
    from FunPayAPI.common import enums, exceptions

    HAS_FUNPAYAPI = True
    FUNPAY_IMPORT_ERROR = ""
except Exception as exc:  # библиотека не установлена или сломана
    Account = Runner = None  # type: ignore
    enums = exceptions = None  # type: ignore
    HAS_FUNPAYAPI = False
    FUNPAY_IMPORT_ERROR = str(exc)


@dataclass
class NewOrderEvent:
    order_id: str
    buyer: str
    amount: int
    price: float
    status: str = ""
    date: str = ""
    title: str = ""


class FunPayClient:
    """Настоящий клиент FunPay."""

    def __init__(self) -> None:
        if not HAS_FUNPAYAPI:
            raise RuntimeError(
                "FunPayAPI не установлен. Выполните:\n"
                "  pip install --break-system-packages FunPayAPI\n"
                f"Ошибка импорта: {FUNPAY_IMPORT_ERROR}"
            )
        self.email = getattr(config, "FUNPAY_EMAIL", "")
        self.password = getattr(config, "FUNPAY_PASSWORD", "")
        self.acc = Account(
            golden_key=config.GOLDEN_KEY,
            user_agent=config.USER_AGENT,
            requests_timeout=config.REQUEST_TIMEOUT,
        )
        # FunPay теперь требует cookie golden_seal (ставится на главной странице),
        # поэтому все запросы идут через одну сессию, а не через requests.get/post библиотеки.
        self.session = requests.Session()
        self.session.headers.update(
            {
                "user-agent": config.USER_AGENT,
                "accept-language": "ru-RU,ru;q=0.9,en;q=0.8",
            }
        )
        self.session.cookies.set("golden_key", config.GOLDEN_KEY, domain="funpay.com", path="/")
        self.acc.method = self._method
        self.connected = False
        self._game_id: int | None = config.CATEGORY_ID or None

    def _method(self, request_method: str, api_method: str, headers: dict, payload, exclude_phpsessid: bool = False,
                raise_not_200: bool = False) -> requests.Response:
        """Подмена Account.method: единая сессия + троттлинг + ожидание при 429."""
        global _RATE_BLOCK_UNTIL
        link = api_method if api_method.startswith("https://funpay.com") else "https://funpay.com/" + api_method
        resp = None
        for attempt in range(1, 3):
            _throttle()
            resp = self.session.request(
                request_method, link, headers=headers, data=payload, timeout=config.REQUEST_TIMEOUT
            )
            if resp.status_code == 429:
                _RATE_BLOCK_UNTIL = time.time() + 25
                log.warning("FunPay 429 (слишком много запросов): %s — пауза 25 сек", api_method)
                if attempt == 1:
                    continue
            break
        if resp.status_code == 403:
            raise exceptions.UnauthorizedError(resp)
        if resp.status_code != 200 and raise_not_200:
            raise exceptions.RequestFailedError(resp)
        return resp

    # --- сессия ---

    def _login_with_credentials(self) -> bool:
        """Полный вход через email/password + Turnstile (если нужно). Возвращает True если успешно."""
        if not self.email or not self.password:
            return False
        try:
            log.info("Пытаюсь войти через email/password...")
            # 1. Получаем страницу логина для csrf_token
            resp = self.session.get("https://funpay.com/account/login", timeout=config.REQUEST_TIMEOUT)
            if resp.status_code != 200:
                return False
            soup = BeautifulSoup(resp.text, "html.parser")
            csrf_input = soup.find("input", {"name": "csrf_token"})
            csrf = csrf_input["value"] if csrf_input else ""
            # 2. Пытаемся войти (Turnstile может не требоваться если golden_key валиден)
            payload = {
                "csrf_token": csrf,
                "login": self.email,
                "password": self.password,
            }
            # Turnstile токен — если есть cloudflare challenge, придётся решать отдельно
            # но обычно при валидном golden_key он не нужен
            resp = self.session.post(
                "https://funpay.com/account/login",
                data=payload,
                headers={"x-requested-with": "XMLHttpRequest", "content-type": "application/x-www-form-urlencoded"},
                timeout=config.REQUEST_TIMEOUT,
                allow_redirects=True,
            )
            # 3. Проверяем успех — обновляем аккаунт
            self.acc.get(update_phpsessid=False)
            phpsessid = self.session.cookies.get("PHPSESSID")
            if phpsessid:
                self.acc.phpsessid = phpsessid
            self.acc.runner = None
            username = getattr(self.acc, "username", None)
            if username:
                log.info("Вход через email/password успешен (%s)", username)
                return True
        except Exception as exc:
            log.warning("Вход через email/password не удался: %s", exc)
        return False

    def connect(self) -> None:
        try:
            self.acc.get()
        except exceptions.UnauthorizedError:
            log.warning("Golden key недействителен, пробую войти по email/password...")
            if not self._login_with_credentials():
                raise
        self.acc.runner = None
        self.connected = True
        username = getattr(self.acc, "username", None) or "аккаунт"
        log.info("Вход на FunPay выполнен (%s)", username)

    def relogin(self) -> None:
        # PHPSESSID хранится в нашей общей сессии, а не в response.cookies (из-за этого
        # прежний вызов acc.get(update_phpsessid=True) падал с KeyError: 'PHPSESSID').
        self.session.cookies.pop("PHPSESSID", None)
        try:
            self.acc.get(update_phpsessid=False)
        except exceptions.UnauthorizedError:
            log.warning("Сессия истекла, пробую перевойти по email/password...")
            if not self._login_with_credentials():
                raise
        phpsessid = self.session.cookies.get("PHPSESSID")
        if phpsessid:
            self.acc.phpsessid = phpsessid
        self.acc.runner = None
        self.connected = True
        log.info("Сессия FunPay обновлена")

    # --- лот ---

    def get_game_id(self) -> int:
        if self._game_id:
            return self._game_id
        sub = self.acc.get_subcategory(enums.SubCategoryTypes.COMMON, config.SUBCATEGORY_ID)
        if sub is None:
            self.relogin()
            sub = self.acc.get_subcategory(enums.SubCategoryTypes.COMMON, config.SUBCATEGORY_ID)
        if sub is None:
            raise RuntimeError(
                f"Подкатегория {config.SUBCATEGORY_ID} не найдена. Проверьте SUBCATEGORY_ID в .env"
            )
        self._game_id = sub.category.id
        log.info("ID игры для подкатегории %s: %s", config.SUBCATEGORY_ID, self._game_id)
        return self._game_id

    def raise_lot(self) -> tuple[bool, int]:
        """Поднимает лот. Возвращает (успех, через сколько секунд можно повторить, если рано)."""
        game_id = self.get_game_id()
        try:
            self.acc.raise_lots(game_id, subcategories=[config.SUBCATEGORY_ID])
            return True, 0
        except exceptions.RaiseError as exc:
            wait = getattr(exc, "wait_time", None) or 0
            msg = getattr(exc, "message", None) or str(exc)
            if wait:
                log.info("Подъём пока недоступен, ждём %s сек (%s)", wait, msg)
                return False, int(wait)
            log.warning("Не удалось поднять лоты: %s", msg)
            return False, 0

    def _get_lot_fields(self, lot_id: int):
        """Читает поля лота из формы редактирования (FunPayAPI 1.1.0 ждёт JSON, FunPay отдаёт HTML)."""
        if BeautifulSoup is None:
            raise RuntimeError("Не установлен beautifulsoup4: pip install --break-system-packages beautifulsoup4")
        headers = {
            "accept": "*/*",
            "content-type": "application/json",
            "x-requested-with": "XMLHttpRequest",
        }
        resp = self.acc.method("get", f"lots/offerEdit?offer={lot_id}", headers, {}, raise_not_200=True)
        soup = BeautifulSoup(resp.text, "html.parser")
        form = soup.find("form", {"class": "form-offer-editor"})
        if form is None:
            form = soup.find("form", action=lambda v: bool(v) and "offerSave" in v)
        if form is None:
            raise RuntimeError("Не нашёл форму редактирования лота (возможно, сессия истекла)")

        fields: dict[str, str] = {}
        for el in form.find_all(["input", "textarea", "select"]):
            name = el.get("name")
            if not name:
                continue
            if el.name == "textarea":
                fields[name] = el.text or ""
            elif el.name == "select":
                opt = el.find("option", selected=True) or el.find("option")
                fields[name] = (opt.get("value") or "") if opt else ""
            elif el.get("type") == "checkbox":
                if el.has_attr("checked"):
                    fields[name] = el.get("value") or "on"
            else:
                fields[name] = el.get("value") or ""

        from FunPayAPI import types as fp_types

        return fp_types.LotFields(int(lot_id), fields)

    def update_lot(self, amount: int, create_from_template: bool = False,
                   secrets: list[str] | None = None) -> bool:
        """Обновляет цену/название/описание/количество лота (или создаёт новый из шаблона).

        secrets — список строк "логин:пароль" для встроенной автовыдачи FunPay.
        """
        lot_id = config.LOT_ID
        source_id = config.TEMPLATE_LOT_ID if create_from_template else lot_id
        if not source_id:
            raise RuntimeError("Задайте LOT_ID (или TEMPLATE_LOT_ID) в .env")
        fields = self._get_lot_fields(source_id)
        try:
            cfg_price = float(config.LOT_PRICE)
        except Exception:
            cfg_price = 0.45
        if create_from_template:
            fields.fields["offer_id"] = "0"
            desc = config.lot_description()
            fields.title_ru = config.LOT_TITLE
            fields.description_ru = desc
            if config.LOT_TITLE_EN:
                fields.title_en = config.LOT_TITLE_EN
            if config.LOT_DESC_EN_FILE:
                fields.description_en = config.lot_description_en()
            fields.price = cfg_price
        else:
            # НЕ ТРОГАЕМ то, что владелец поменял в лоте руками (название/описание/цену).
            # Меняем только наличие, секреты автовыдачи и активность.
            cur_price = float(fields.price or 0)
            if cur_price <= 0:
                fields.price = cfg_price
        fields.amount = amount
        fields.active = True
        if secrets is not None:
            fields.fields["secrets"] = "\n".join(secrets)
            fields.fields["auto_delivery"] = "on" if secrets else ""
        self.acc.save_lot(fields)
        if create_from_template:
            log.warning(
                "Лот создан из шаблона! Откройте FunPay, найдите лот и впишите его ID в LOT_ID (в .env)"
            )
        return True

    def get_lot_secrets(self) -> list[str]:
        """Список строк "логин:пароль" из встроенной автовыдачи лота."""
        if not config.LOT_ID:
            return []
        fields = self._get_lot_fields(config.LOT_ID)
        return [x.strip() for x in (fields.fields.get("secrets") or "").splitlines() if x.strip()]

    # --- все лоты продавца / мультилот ---

    def get_my_lots(self) -> list[dict]:
        """Все лоты продавца: id, title, price, subcategory id/name, category id."""
        user = self.acc.get_user(self.acc.id)
        out = []
        for lot in user.get_lots():
            sub = lot.subcategory
            cat = getattr(sub, "category", None)
            out.append({
                "id": str(lot.id),
                "title": lot.title or "",
                "price": float(lot.price or 0),
                "subcategory": getattr(sub, "name", "") or "",
                "subcategory_id": int(getattr(sub, "id", 0) or 0),
                "category_id": int(getattr(cat, "id", 0) or 0) if cat is not None else 0,
            })
        return out

    def get_lot_dict(self, lot_id: int | str) -> dict:
        """Поля лота в виде простого словаря (title/description/secrets/auto/amount/price/active)."""
        f = self._get_lot_fields(int(lot_id))
        fl = f.fields
        return {
            "id": str(lot_id),
            "title": f.title_ru or "",
            "title_en": f.title_en or "",
            "description": f.description_ru or "",
            "description_en": f.description_en or "",
            "price": float(f.price or 0),
            "amount": int(f.amount or 0),
            "active": bool(f.active),
            "auto_delivery": fl.get("auto_delivery") == "on",
            "secrets": [x.strip() for x in (fl.get("secrets") or "").splitlines() if x.strip()],
            "payment_msg": fl.get("fields[payment_msg][ru]") or "",
            "payment_msg_en": fl.get("fields[payment_msg][en]") or "",
            "raw": f,
        }

    def save_lot_dict(self, lot_id: int | str, *, title: str | None = None,
                      description: str | None = None, price: float | None = None,
                      amount: int | None = None, active: bool | None = None,
                      secrets: list[str] | None = None, auto_delivery: bool | None = None,
                      payment_msg: str | None = None, title_en: str | None = None,
                      description_en: str | None = None, payment_msg_en: str | None = None) -> bool:
        f = self._get_lot_fields(int(lot_id))
        if title is not None:
            f.title_ru = title
        if description is not None:
            f.description_ru = description
        if title_en is not None:
            f.title_en = title_en
        if description_en is not None:
            f.description_en = description_en
        if price is not None:
            f.price = float(price)
        if amount is not None:
            f.amount = int(amount)
        if active is not None:
            f.active = bool(active)
        if secrets is not None:
            f.fields["secrets"] = "\n".join(secrets)
            f.fields["auto_delivery"] = "on" if secrets else ""
        if auto_delivery is not None:
            f.fields["auto_delivery"] = "on" if auto_delivery else ""
        if payment_msg is not None:
            f.fields["fields[payment_msg][ru]"] = payment_msg
        if payment_msg_en is not None:
            f.fields["fields[payment_msg][en]"] = payment_msg_en
        self.acc.save_lot(f)
        return True

    def raise_lots_group(self, category_id: int, subcategory_id: int) -> tuple[bool, int]:
        """Поднимает лоты одной подкатегории указанной категории."""
        try:
            self.acc.raise_lots(int(category_id), subcategories=[int(subcategory_id)])
            return True, 0
        except exceptions.RaiseError as exc:
            wait = getattr(exc, "wait_time", None) or 0
            msg = getattr(exc, "message", None) or str(exc)
            if wait:
                log.info("Подъём %s/%s: ждём %s сек (%s)", category_id, subcategory_id, wait, msg)
                return False, int(wait)
            log.warning("Подъём %s/%s не удался: %s", category_id, subcategory_id, msg)
            return False, 0

    # --- сообщения ---

    def _send_message(self, chat_id, text: str) -> bool:
        """Отправка сообщения через runner/ (своя, т.к. разбор ответа в FunPayAPI устарел)."""
        import json

        headers = {
            "accept": "*/*",
            "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
            "x-requested-with": "XMLHttpRequest",
        }
        request = {
            "action": "chat_message",
            "data": {"node": chat_id, "last_message": -1, "content": text or ""},
        }
        objects = [
            {
                "type": "chat_node",
                "id": chat_id,
                "tag": "00000000",
                "data": {"node": chat_id, "last_message": -1, "content": ""},
            }
        ]
        payload = {
            "objects": json.dumps(objects),
            "request": json.dumps(request),
            "csrf_token": self.acc.csrf_token,
        }
        _throttle()
        resp = self.session.post(
            "https://funpay.com/runner/", headers=headers, data=payload, timeout=config.REQUEST_TIMEOUT
        )
        if resp.status_code != 200:
            log.warning("Отправка сообщения: HTTP %s", resp.status_code)
            return False
        try:
            data = resp.json()
        except Exception:
            log.warning("Отправка сообщения: ответ не JSON: %s", resp.text[:200])
            return False
        resp_obj = data.get("response")
        if not resp_obj or resp_obj.get("error") is not None:
            log.warning("Сообщение не доставлено: %s", (resp_obj or {}).get("error") or data)
            return False
        return True

    def send_to_buyer(self, username: str, text: str) -> bool:
        chat = self.acc.get_chat_by_name(username, True)
        if chat is None:
            log.warning("Чат с покупателем %s не найден", username)
            return False
        return self._send_message(chat.id, text)

    # --- заказы ---

    def paid_orders(self) -> list[NewOrderEvent]:
        """Оплаченные, но ещё не выполненные заказы (на случай простоя бота)."""
        _, orders = self.acc.get_sells(
            state="paid", include_paid=True, include_closed=False, include_refunded=False
        )
        return [
            NewOrderEvent(str(o.id), o.buyer_username, int(o.amount or 1), float(o.price or 0))
            for o in orders
        ]

    def closed_order_ids(self) -> list[str]:
        _, orders = self.acc.get_sells(
            state="closed", include_paid=False, include_closed=True, include_refunded=False
        )
        return [str(o.id) for o in orders]

    def recent_orders(self) -> list[NewOrderEvent]:
        """Оплаченные и завершённые продажи (для сверки пропущенных заказов)."""
        result: dict[str, NewOrderEvent] = {}
        for kwargs in (
            dict(state="paid", include_paid=True, include_closed=False, include_refunded=False),
            dict(state="closed", include_paid=False, include_closed=True, include_refunded=False),
        ):
            _, orders = self.acc.get_sells(**kwargs)
            for o in orders:
                raw_date = getattr(o, "date", "") or ""
                if hasattr(raw_date, "strftime"):
                    raw_date = raw_date.strftime("%Y-%m-%d %H:%M:%S")
                result[str(o.id)] = NewOrderEvent(
                    order_id=str(o.id),
                    buyer=o.buyer_username,
                    amount=int(o.amount or 1),
                    price=float(o.price or 0),
                    status=getattr(o.status, "name", str(o.status)),
                    date=str(raw_date),
                    title=getattr(o, "title", None) or getattr(o, "description", None) or "",
                )
        return list(result.values())

    def order_info(self, order_id: str) -> dict:
        order = self.acc.get_order(str(order_id))
        review = getattr(order, "review", None)
        status = getattr(order.status, "name", str(order.status))
        sub = getattr(order, "subcategory", None)
        return {
            "id": order.id,
            "buyer": order.buyer_username,
            "price": order.sum,
            "status": status,
            "title": getattr(order, "title", None) or getattr(order, "short_description", None) or "",
            "subcategory": getattr(sub, "name", "") if sub is not None else "",
            "subcategory_id": getattr(sub, "id", 0) if sub is not None else 0,
            "has_review": review is not None,
            "review_stars": getattr(review, "stars", None),
            "review_text": getattr(review, "text", None),
            "review_reply": getattr(review, "reply", None),
        }

    def reply_review(self, order_id: str, text: str) -> bool:
        """Ответ продавца на отзыв (POST orders/review, как форма «Ответ продавца» на сайте)."""
        headers = {
            "accept": "*/*",
            "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
            "x-requested-with": "XMLHttpRequest",
        }
        payload = {
            "authorId": self.acc.id,
            "text": text,
            "rating": "",
            "csrf_token": self.acc.csrf_token,
            "orderId": str(order_id),
        }
        try:
            _throttle()
            resp = self.session.post(
                "https://funpay.com/orders/review",
                headers=headers,
                data=payload,
                timeout=config.REQUEST_TIMEOUT,
            )
            data = resp.json()
        except Exception as exc:
            log.warning("Ответ на отзыв #%s: ошибка запроса: %s", order_id, exc)
            return False
        if data.get("error"):
            log.warning("Ответ на отзыв #%s не отправлен: %s", order_id, data.get("msg"))
            return False
        return True

    # --- события ---

    def events(self):
        self.acc.runner = None
        # сообщения в чатах не нужны — слушаем только заказы (меньше запросов и риска ошибок)
        for event in Runner(self.acc, disable_message_requests=True).listen(
            requests_delay=config.RUNNER_DELAY
        ):
            if event.type is enums.EventTypes.NEW_ORDER:
                o = event.order
                yield NewOrderEvent(
                    order_id=str(o.id),
                    buyer=o.buyer_username,
                    amount=int(o.amount or 1),
                    price=float(o.price or 0),
                    title=getattr(o, "title", None) or getattr(o, "short_description", None) or "",
                )


class DryRunClient:
    """Тестовый режим: ничего не отправляет на FunPay, только пишет в лог."""

    def __init__(self) -> None:
        self.connected = False
        self.username = "dry-run-seller"

    def connect(self) -> None:
        self.connected = True
        log.info("[DRY-RUN] Вход на FunPay (эмуляция) выполнен (%s)", self.username)

    def relogin(self) -> None:
        log.info("[DRY-RUN] Сессия обновлена (эмуляция)")

    def get_game_id(self) -> int:
        log.info("[DRY-RUN] ID игры для подкатегории %s определён (эмуляция)", config.SUBCATEGORY_ID)
        return 0

    def raise_lot(self) -> tuple[bool, int]:
        log.info("[DRY-RUN] Поднимаю лот подкатегории %s (эмуляция)", config.SUBCATEGORY_ID)
        return True, 0

    def update_lot(self, amount: int, create_from_template: bool = False,
                   secrets: list[str] | None = None) -> bool:
        action = "Создаю лот из шаблона" if create_from_template else "Обновляю лот"
        log.info(
            "[DRY-RUN] %s: цена=%s, кол-во=%s, секретов=%s, название=%r (эмуляция)",
            action,
            config.LOT_PRICE,
            amount,
            len(secrets) if secrets is not None else "-",
            config.LOT_TITLE[:40] + "…",
        )
        return True

    def send_to_buyer(self, username: str, text: str) -> bool:
        log.info("[DRY-RUN] Сообщение покупателю %s:\n%s", username, text)
        return True

    def reply_review(self, order_id: str, text: str) -> bool:
        log.info("[DRY-RUN] Ответ продавца на отзыв #%s:\n%s", order_id, text)
        return True

    def get_lot_secrets(self) -> list[str]:
        return []

    def get_my_lots(self) -> list[dict]:
        return []

    def get_lot_dict(self, lot_id):
        return {"id": str(lot_id), "title": "DRY", "description": "", "price": config.LOT_PRICE,
                "amount": 50, "active": True, "auto_delivery": True, "secrets": ["dry-link"],
                "payment_msg": "", "raw": None}

    def save_lot_dict(self, lot_id, **kwargs) -> bool:
        log.info("[DRY-RUN] save_lot_dict %s: %s", lot_id, list(kwargs.keys()))
        return True

    def raise_lots_group(self, category_id: int, subcategory_id: int) -> tuple[bool, int]:
        log.info("[DRY-RUN] Поднимаю лоты категории %s / подкатегории %s", category_id, subcategory_id)
        return True, 0

    def paid_orders(self) -> list[NewOrderEvent]:
        return []

    def closed_order_ids(self) -> list[str]:
        return []

    def recent_orders(self) -> list[NewOrderEvent]:
        return []

    def order_info(self, order_id: str) -> dict:
        return {
            "id": order_id,
            "buyer": "dry-run-buyer",
            "price": config.LOT_PRICE,
            "status": "CLOSED",
            "has_review": True,
            "review_stars": 5,
            "review_text": "Супер!",
            "review_reply": None,
        }

    def events(self):
        log.info("[DRY-RUN] Слушаю события FunPay (эмуляция, событий не будет)")
        while True:
            time.sleep(3600)
            yield from ()


def make_client():
    if config.DRY_RUN:
        log.warning("Бот запущен в ТЕСТОВОМ режиме (DRY_RUN): запросы на FunPay не уходят")
        return DryRunClient()
    return FunPayClient()
