"""Bale formatters — shared implementations with in-bot AI/purchase flows."""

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
    "BaleNavFormatter",
    "BaleStatusFormatter",
    "reply_keyboard",
]


class BaleStatusFormatter(PlatformStatusFormatter):
    pass


class BaleNavFormatter(PlatformNavFormatter):
    def __init__(self) -> None:
        super().__init__(ai_in_bot=True, in_bot_purchase=True)
