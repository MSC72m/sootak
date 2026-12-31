"""Transcription -> billing reservation adapter (Req 8.1-8.3, 8.5).

Wires the transcription pipeline to the billing module's pre-paid reservation
API (``BillingService.reserve/settle/release``) without leaking billing
internals into transcription. The reservation identity is derived
deterministically from the ``transcription_id`` so that settle/release at
completion/failure/cancel can address the same hold that was created at job
creation, and every transition stays idempotent.

Billing core files (services/repositories/models/entities) are NOT modified --
this adapter only *calls* the existing public ``BillingService`` API, exactly
as other call sites do (built via the composition-root factory).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sootak.modules.billing.domain.enums import DeductionReason


if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sootak.modules.billing.application.credit_service import BillingService


logger = logging.getLogger(__name__)


def reservation_id_for(transcription_id: str) -> str:
    """Deterministic reservation id for a transcription job.

    Keyed on the transcription id so reserve (at creation) and settle/release
    (at completion/failure/cancel) all address the same reservation without any
    extra persisted state on the transcription row.
    """
    return f"transcription:{transcription_id}"


class TranscriptionBillingAdapter:
    """Concrete ``TranscriptionBillingPort`` backed by ``BillingService``."""

    def __init__(
        self,
        billing_service: BillingService,
        *,
        cost_per_minute: int,
        entitlement_gate: (
            Callable[..., Awaitable[dict[str, object]]] | None
        ) = None,
    ) -> None:
        self._billing = billing_service
        self._cost_per_minute = max(0, int(cost_per_minute))
        # Optional subscription/welcome-trial policy check (EntitlementService.
        # check_transcription_entitlement). Injected at the composition root;
        # ``None`` keeps legacy behavior (credits-only enforcement).
        self._entitlement_gate = entitlement_gate

    def _estimate_credits(self, duration_sec: float) -> int:
        """Duration (seconds) -> integer credit cost, minimum 1 credit."""
        duration_minutes = max(0.0, float(duration_sec)) / 60.0
        return max(1, int(duration_minutes * self._cost_per_minute))

    async def check_entitlement(
        self,
        *,
        user_id: str,
        estimated_duration_sec: float,
    ) -> None:
        """Run the subscription/welcome-trial policy gate (when wired).

        Re-raises the billing-domain error untouched; the transcription service
        maps it onto its own HTTP-mapped error and cancels the just-created row.
        """
        if self._entitlement_gate is None:
            return
        await self._entitlement_gate(
            user_id=user_id,
            estimated_duration_sec=estimated_duration_sec,
        )

    async def reserve(
        self,
        *,
        user_id: str,
        transcription_id: str,
        estimated_duration_sec: float,
    ) -> None:
        amount = self._estimate_credits(estimated_duration_sec)
        # Propagates InsufficientCreditsError to the caller (job creation is
        # rejected). Idempotent by reservation id.
        await self._billing.reserve(
            user_id=user_id,
            reservation_id=reservation_id_for(transcription_id),
            amount=amount,
            reference_id=transcription_id,
        )
        logger.info(
            "reserved transcription credits: transcription_id=%s, amount=%s, "
            "estimated_duration_sec=%.2f",
            transcription_id,
            amount,
            estimated_duration_sec,
        )

    async def settle(
        self,
        *,
        transcription_id: str,
        actual_duration_sec: float,
        # Optional cost metadata for usage-cost ledger
        provider: str = "openai_whisper",
        model: str = "scribe_v2",
        asr_latency_ms: float | None = None,
        asr_request_count: int | None = None,
        asr_retry_count: int | None = None,
        estimated_tokens: int | None = None,
    ) -> None:
        actual_amount = self._estimate_credits(actual_duration_sec)
        # Build cost metadata for usage-cost ledger
        cost_metadata = {
            "feature_type": "transcription",
            "provider": provider,
            "model": model,
            "reference_id": transcription_id,
            "audio_duration_sec": actual_duration_sec,
            "asr_latency_ms": asr_latency_ms,
            "asr_request_count": asr_request_count,
            "asr_retry_count": asr_retry_count,
            "estimated_tokens": estimated_tokens,
        }
        try:
            await self._billing.settle(
                reservation_id=reservation_id_for(transcription_id),
                actual_amount=actual_amount,
                reason=DeductionReason.TRANSCRIPTION,
                cost_metadata=cost_metadata,
            )
        except ValueError:
            # No reservation exists for this job (e.g. it was created while
            # billing was disabled). Nothing to settle -- treat as a no-op.
            logger.info(
                "no reservation to settle for transcription_id=%s", transcription_id
            )
            return
        logger.info(
            "settled transcription credits: transcription_id=%s, actual_amount=%s, "
            "actual_duration_sec=%.2f",
            transcription_id,
            actual_amount,
            actual_duration_sec,
        )

    async def release(self, *, transcription_id: str) -> None:
        try:
            await self._billing.release(
                reservation_id=reservation_id_for(transcription_id)
            )
        except ValueError:
            # No reservation to release -- idempotent no-op.
            logger.info(
                "no reservation to release for transcription_id=%s", transcription_id
            )
            return
        logger.info(
            "released transcription reservation: transcription_id=%s", transcription_id
        )


class NoopTranscriptionBilling:
    """No-op billing port used when billing is disabled or not wired.

    Keeps the transcription pipeline fully functional (and existing unit tests
    green) without a billing backend.
    """

    async def check_entitlement(
        self,
        *,
        user_id: str,
        estimated_duration_sec: float,
    ) -> None:
        return None

    async def reserve(
        self,
        *,
        user_id: str,
        transcription_id: str,
        estimated_duration_sec: float,
    ) -> None:
        return None

    async def settle(
        self,
        *,
        transcription_id: str,
        actual_duration_sec: float,
        provider: str = "openai_whisper",
        model: str = "scribe_v2",
        asr_latency_ms: float | None = None,
        asr_request_count: int | None = None,
        asr_retry_count: int | None = None,
        estimated_tokens: int | None = None,
    ) -> None:
        return None

    async def release(self, *, transcription_id: str) -> None:
        return None
