"""Уведомления админу в Telegram (необязательно, через стандартную библиотеку)."""
from __future__ import annotations

import json
import logging
import urllib.request

import config

log = logging.getLogger("notifier")


def send(text: str) -> None:
    if not (config.TG_TOKEN and config.TG_CHAT):
        log.info("[ADMIN] %s", text)
        return
    try:
        payload = json.dumps(
            {"chat_id": config.TG_CHAT, "text": text[:4000], "disable_web_page_preview": True}
        ).encode("utf-8")
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{config.TG_TOKEN}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
    except Exception as exc:
        log.warning("Не удалось отправить уведомление в Telegram: %s", exc)
