"""Regression test for accurate transcription settlement duration.

Covers BUG-20 — usage duration is fabricated as `chunk_total * 25.0` instead of actual duration.

See docs/billing/bug-inventory-v1.md.
"""

from __future__ import annotations

import pytest

from tests.billing.regressions.conftest import read_source


pytestmark = [pytest.mark.billing]


def test_bug20_usage_duration_not_fabricated_from_chunk_count() -> None:
    """BUG-20: billable duration must derive from actual audio duration, not chunk_total * 25.0."""
    source = read_source("modules/transcription/application/worker_services.py")
    normalized = source.replace(" ", "")
    assert "chunk_total*25.0" not in normalized, (
        "transcription usage event bills chunk_total * 25.0 seconds instead of the real duration; "
        "settlement (Req 8.2) must use the actual transcription/chunk duration"
    )
