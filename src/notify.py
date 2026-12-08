"""Avisos opcionales por Telegram (si TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID están definidos)."""
import logging

import requests

from .config import env

log = logging.getLogger("notify")


def send(text: str) -> None:
    token, chat = env("TELEGRAM_BOT_TOKEN"), env("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return
    try:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True}, timeout=20)
    except Exception as e:
        log.warning("No se pudo enviar el aviso de Telegram: %s", e)
