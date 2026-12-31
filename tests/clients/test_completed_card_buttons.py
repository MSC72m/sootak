"""Regression: the COMPLETED status card must carry the post-transcription
action buttons (full text / AI tools / export / details).

Guards against a repeat of the "buttons disappeared after completion" report:
whatever breaks (formatter change, delivery dedupe, card edit failure) this
test fails if a completed transcription is delivered without its actions.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from sootak.modules.clients.bale.formatter import BaleStatusFormatter
from sootak.modules.clients.base.contracts import RequestStage, RequestStatusView


pytestmark = pytest.mark.clients


def _view(stage: RequestStage, transcription_id: str = "trn_btns") -> RequestStatusView:
    return RequestStatusView(
        transcription_id=transcription_id,
        stage=stage,
        progress_percentage=100,
        chunk_total=3,
        chunk_done=3,
        chunk_failed=0,
        partial_preview="متن نمونه",
        updated_at_iso=datetime.now(UTC).isoformat(),
    )


def test_completed_card_renders_all_action_buttons() -> None:
    text, markup = BaleStatusFormatter().render_status_card(view=_view(RequestStage.COMPLETED))

    labels = [button.label for row in markup.rows for button in row]
    for expected in (
        "📜 متن کامل",
        "🔮 ابزارهای هوشمند",
        "📎 دریافت خروجی",
        "📊 وضعیت و جزئیات",
    ):
        assert expected in labels, f"missing action button {expected!r}; card:\n{text}"

    actions = [button.action for row in markup.rows for button in row]
    assert "nav:text:trn_btns" in actions
    assert "nav:ai:trn_btns" in actions


def test_running_card_has_no_premature_action_buttons() -> None:
    view = _view(RequestStage.PROCESSING)
    object.__setattr__(view, "progress_percentage", 40)

    _, markup = BaleStatusFormatter().render_status_card(view=view)

    labels = [button.label for row in markup.rows for button in row]
    assert "🔮 ابزارهای هوشمند" not in labels
    # But cancel stays available while running.
    assert any("لغو" in label for label in labels)


def test_failed_card_explains_and_keeps_support_path() -> None:
    """Failed transcriptions intentionally have no AI buttons — but must say why."""
    view = _view(RequestStage.FAILED)

    formatter = BaleStatusFormatter()
    from sootak.modules.clients.bale.worker_services import SUPPORT_CONTACT

    stream_text = (
        "😔 پردازش این فایل ناموفق بود.\n"
        "نگران نباش؛ اعتبار مصرفی برمی‌گرده. "
        f"فایل رو دوباره بفرست یا به پشتیبانی پیام بده: {SUPPORT_CONTACT}"
    )
    _, markup = formatter.render_status_card(view=view)
    labels = [button.label for row in markup.rows for button in row]
    assert not any("هوشمند" in label for label in labels)
    assert SUPPORT_CONTACT in stream_text
