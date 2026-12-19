"""Конфигурация бота. Все параметры берутся из файла .env рядом с кодом."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


_load_env(ENV_PATH)


def _s(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _i(name: str, default: int) -> int:
    try:
        return int(_s(name, str(default)))
    except ValueError:
        return default


def _f(name: str, default: float) -> float:
    try:
        return float(_s(name, str(default)).replace(",", "."))
    except ValueError:
        return default


def _b(name: str, default: bool) -> bool:
    val = _s(name, "").lower()
    if val in ("1", "true", "yes", "да", "on"):
        return True
    if val in ("0", "false", "no", "нет", "off"):
        return False
    return default


# ===== FunPay =====
GOLDEN_KEY = _s("FUNPAY_GOLDEN_KEY")
FUNPAY_EMAIL = _s("FUNPAY_EMAIL")
FUNPAY_PASSWORD = _s("FUNPAY_PASSWORD")
USER_AGENT = _s(
    "FUNPAY_USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
)
REQUEST_TIMEOUT = _f("FUNPAY_TIMEOUT", 15)
# Без ключа автоматически включается тестовый режим
DRY_RUN = _b("DRY_RUN", not bool(GOLDEN_KEY))

SUBCATEGORY_ID = _i("SUBCATEGORY_ID", 1534)
CATEGORY_ID = _i("CATEGORY_ID", 0)  # 0 = определить автоматически

# ===== Лот =====
LOT_ID = _i("LOT_ID", 0)
TEMPLATE_LOT_ID = _i("TEMPLATE_LOT_ID", 0)
AUTO_CREATE_LOT = _b("AUTO_CREATE_LOT", False)
LOT_PRICE = _f("LOT_PRICE", 0.45)
LOT_AMOUNT_MAX = _i("LOT_AMOUNT_MAX", 999)
AUTO_UPDATE_LOT = _b("AUTO_UPDATE_LOT", True)
SYNC_LOT_ON_DELIVERY = _b("SYNC_LOT_ON_DELIVERY", True)

LOT_TITLE = _s(
    "LOT_TITLE",
    "Вся Машина 🚘 все уровни пройдены ✅ 50м 💰  500к монет 🪙 АВТОВЫДАЧА ЗА ОТЗЫВ ещё 1 аккаунт в подарок 🎁",
)
LOT_DESC_FILE = _s("LOT_DESC_FILE", "lot_description.txt")

# Английская версия (FunPay требует корректный английский текст, если он заполнен).
# Пусто = оставить то, что уже написано в лоте.
LOT_TITLE_EN = _s("LOT_TITLE_EN", "All Cars 🚘 all levels completed ✅ 50M 💰 500K coins 🪙 AUTO-DELIVERY FOR REVIEW +1 account 🎁")
LOT_DESC_EN_FILE = _s("LOT_DESC_EN_FILE", "lot_description_en.txt")

# ===== Поднятие =====
RAISE_INTERVAL_HOURS = _f("RAISE_INTERVAL_HOURS", 4.0)
RAISE_JITTER_MINUTES = _f("RAISE_JITTER_MINUTES", 10.0)
RAISE_CHECK_INTERVAL = _i("RAISE_CHECK_INTERVAL", 60)

# ===== Выдача =====
# funpay_auto = встроенная автовыдача FunPay (бот держит список аккаунтов в лоте актуальным)
# chat        = бот сам присылает логин/пароль в чат (автовыдача FunPay выключается)
DELIVERY_MODE = _s("DELIVERY_MODE", "funpay_auto").lower()
if DELIVERY_MODE not in ("funpay_auto", "chat"):
    DELIVERY_MODE = "funpay_auto"
AUTO_MSG_FILE = _s("AUTO_MSG_FILE", "message_auto.txt")

BONUS_ENABLED = _b("BONUS_ENABLED", True)
BONUS_MIN_STARS = _i("BONUS_MIN_STARS", 0)  # 0 = за любой отзыв
DELIVERY_TEXT_FILE = _s("DELIVERY_TEXT_FILE", "message_delivery.txt")
BONUS_TEXT_FILE = _s("BONUS_TEXT_FILE", "message_bonus.txt")

# Ответ продавца на отзыв (как в кабинете FunPay «Ответ продавца»)
REVIEW_REPLY_ENABLED = _b("REVIEW_REPLY_ENABLED", True)
REVIEW_REPLY_FILE = _s("REVIEW_REPLY_FILE", "review_reply.txt")

# ===== Опрос FunPay =====
RUNNER_DELAY = _i("RUNNER_DELAY", 6)
REVIEW_POLL_INTERVAL = _i("REVIEW_POLL_INTERVAL", 90)
RELOGIN_INTERVAL_MIN = _i("RELOGIN_INTERVAL_MIN", 45)
RECONCILE_INTERVAL = _i("RECONCILE_INTERVAL", 180)

# ===== Telegram =====
TG_TOKEN = _s("TELEGRAM_BOT_TOKEN")
TG_CHAT = _s("TELEGRAM_CHAT_ID")

# ===== Прочее =====
DB_PATH = BASE_DIR / _s("DB_FILE", "funpay_bot.db")
LOG_DIR = BASE_DIR / "logs"


def lot_description() -> str:
    """Полное описание лота из файла lot_description.txt."""
    return (BASE_DIR / LOT_DESC_FILE).read_text(encoding="utf-8").strip()


def lot_description_en() -> str:
    """Английское описание лота (если задано)."""
    if not LOT_DESC_EN_FILE:
        return ""
    return (BASE_DIR / LOT_DESC_EN_FILE).read_text(encoding="utf-8").strip()
