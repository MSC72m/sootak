"""Telegram formatters — shared implementations with MiniApp-deep-link flows."""

from __future__ import annotations

from sootak.modules.clients.base.formatter import (
    _REPLY_KEYBOARD,
    _STAGE_LABELS,
    _WELCOME_TEXT,
    PlatformNavFormatter,
    PlatformStatusFormatter,
    reply_keyboard,
)


__all__ = [
    "_REPLY_KEYBOARD",
    "_STAGE_LABELS",
    "_WELCOME_TEXT",
    "TelegramNavFormatter",
    "TelegramStatusFormatter",
    "reply_keyboard",
]


class TelegramStatusFormatter(PlatformStatusFormatter):
    pass


class TelegramNavFormatter(PlatformNavFormatter):
    def __init__(self) -> None:
        super().__init__(ai_in_bot=False, in_bot_purchase=False)
