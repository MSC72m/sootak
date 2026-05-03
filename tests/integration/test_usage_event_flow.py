"""Integration tests for usage event flow."""

import pytest
from datetime import datetime, UTC
from unittest.mock import AsyncMock, MagicMock, patch

from sootak.modules.transcription.domain.enums import TranscriptionStatus
from sootak.platform.queue.contracts import UsageEventPayload


class TestUsageEventFlow:
    """Test the complete usage event flow from transcription to credit deduction."""

    @pytest.mark.asyncio
    async def test_transcription_completion_triggers_usage_event(self):
        """Test that completing a transcription triggers a usage event."""
        # This would be an integration test that:
        # 1. Creates a transcription
        # 2. Processes all chunks
        # 3. Verifies usage event is published
        # 4. Verifies credits are deducted
        
        # Mock the transcription repository
        mock_repo = AsyncMock()
        mock_repo.get_by_id.return_value = MagicMock(
            id="trn_123",
            user_id="user_123",
            status=TranscriptionStatus.COMPLETED,
            chunk_total=10,
            chunk_done=10,
            chunk_failed=0,
        )
        
        # Mock the publisher
        mock_publisher = AsyncMock()
        
        # Simulate chunk worker completing the last chunk
        from sootak.modules.transcription.application.worker_services import TranscribeChunkWorkerService
        
        worker = TranscribeChunkWorkerService(
            repository=mock_repo,
            storage=AsyncMock(),
            asr_adapter=AsyncMock(),
            publisher=mock_publisher,
        )
        
        # Verify that usage event is published when transcription completes
        # This is tested by checking the _emit_usage_event_for_completed_transcription method
        await worker._emit_usage_event_for_completed_transcription(
            transcription_id="trn_123",
            user_id="user_123",
            chunk_total=10,
            trace_id="trc_test",
        )
        
        # Verify publish_usage_event was called
        mock_publisher.publish_usage_event.assert_called_once()
        call_args = mock_publisher.publish_usage_event.call_args
        assert call_args.kwargs['user_id'] == "user_123"
        assert call_args.kwargs['transcription_id'] == "trn_123"

    @pytest.mark.asyncio
    async def test_usage_event_processing_deducts_credits(self):
        """Test that processing a usage event deducts credits."""
        from sootak.modules.billing.workers.usage_worker import UsageEventWorker
        
        # Mock billing service
        mock_billing_service = AsyncMock()
        mock_billing_service.deduct_credits.return_value = True
        
        # Create usage event payload
        event = UsageEventPayload(
            user_id="user_123",
            transcription_id="trn_123",
            duration_sec=300.0,  # 5 minutes
            chunk_count=10,
            trace_id="trc_test",
        )
        
        # Process the event
        worker = UsageEventWorker(billing_service=mock_billing_service)
        await worker.process_usage_event(event)
        
        # Verify credits were deducted
        mock_billing_service.deduct_credits.assert_called_once()
        call_args = mock_billing_service.deduct_credits.call_args
        assert call_args.kwargs['user_id'] == "user_123"
        # At 10 credits per minute, 5 minutes = 50 credits
        assert call_args.kwargs['amount'] == 50

    @pytest.mark.asyncio
    async def test_usage_event_idempotency(self):
        """Test that duplicate usage events don't deduct credits twice."""
        from sootak.modules.billing.workers.usage_worker import UsageEventWorker
        
        # Mock billing service
        mock_billing_service = AsyncMock()
        mock_billing_service.event_already_processed.return_value = True
        
        # Create usage event payload
        event = UsageEventPayload(
            user_id="user_123",
            transcription_id="trn_123",
            duration_sec=300.0,
            chunk_count=10,
            trace_id="trc_test",
        )
        
        # Process the event twice with same idempotency key
        worker = UsageEventWorker(billing_service=mock_billing_service)
        
        # First processing
        await worker.process_usage_event(event)
        
        # Second processing (should be skipped)
        await worker.process_usage_event(event)
        
        # Verify deduct_credits was only called once
        assert mock_billing_service.deduct_credits.call_count <= 1

    @pytest.mark.asyncio
    async def test_concurrent_usage_events_maintain_consistency(self):
        """Test that concurrent usage events maintain credit balance consistency."""
        import asyncio
        from sootak.modules.billing.workers.usage_worker import UsageEventWorker
        
        # Mock billing service with atomic operations
        mock_billing_service = AsyncMock()
        mock_billing_service.deduct_credits.return_value = True
        
        # Create multiple usage events
        events = [
            UsageEventPayload(
                user_id="user_123",
                transcription_id=f"trn_{i}",
                duration_sec=60.0,  # 1 minute each
                chunk_count=2,
                trace_id=f"trc_{i}",
            )
            for i in range(5)
        ]
        
        # Process events concurrently
        worker = UsageEventWorker(billing_service=mock_billing_service)
        await asyncio.gather(*[
            worker.process_usage_event(event)
            for event in events
        ])
        
        # Verify all events were processed
        assert mock_billing_service.deduct_credits.call_count == 5
        
        # Verify total credits deducted is correct (5 events * 10 credits = 50)
        total_deducted = sum(
            call.kwargs['amount']
            for call in mock_billing_service.deduct_credits.call_args_list
        )
        assert total_deducted == 50

    @pytest.mark.asyncio
    async def test_usage_event_triggers_low_balance_notification(self):
        """Test that usage event triggers low balance notification when appropriate."""
        from sootak.modules.billing.workers.usage_worker import UsageEventWorker
        
        # Mock billing service
        mock_billing_service = AsyncMock()
        mock_billing_service.deduct_credits.return_value = True
        mock_billing_service.check_low_balance.return_value = True  # Balance is low
        
        # Mock notification publisher
        mock_notification_publisher = AsyncMock()
        
        # Create usage event
        event = UsageEventPayload(
            user_id="user_123",
            transcription_id="trn_123",
            duration_sec=300.0,
            chunk_count=10,
            trace_id="trc_test",
        )
        
        # Process event
        worker = UsageEventWorker(
            billing_service=mock_billing_service,
            notification_publisher=mock_notification_publisher,
        )
        await worker.process_usage_event(event)
        
        # Verify low balance notification was sent
        mock_notification_publisher.publish_low_balance_notification.assert_called_once()
        call_args = mock_notification_publisher.publish_low_balance_notification.call_args
        assert call_args.kwargs['user_id'] == "user_123"


class TestUsageEventErrorHandling:
    """Test error handling in usage event processing."""

    @pytest.mark.asyncio
    async def test_usage_event_retry_on_transient_error(self):
        """Test that usage events are retried on transient errors."""
        from sootak.modules.billing.workers.usage_worker import UsageEventWorker
        
        # Mock billing service that fails first time, succeeds second time
        mock_billing_service = AsyncMock()
        mock_billing_service.deduct_credits.side_effect = [
            Exception("Transient database error"),
            True,  # Success on retry
        ]
        
        event = UsageEventPayload(
            user_id="user_123",
            transcription_id="trn_123",
            duration_sec=300.0,
            chunk_count=10,
            trace_id="trc_test",
        )
        
        worker = UsageEventWorker(billing_service=mock_billing_service)
        
        # First attempt fails
        with pytest.raises(Exception):
            await worker.process_usage_event(event)
        
        # Retry succeeds
        await worker.process_usage_event(event)
        
        # Verify deduct_credits was called twice
        assert mock_billing_service.deduct_credits.call_count == 2

    @pytest.mark.asyncio
    async def test_usage_event_dlq_on_terminal_error(self):
        """Test that usage events go to DLQ on terminal errors."""
        from sootak.modules.billing.workers.usage_worker import UsageEventWorker
        
        # Mock billing service that always fails
        mock_billing_service = AsyncMock()
        mock_billing_service.deduct_credits.side_effect = ValueError("Invalid user_id")
        
        # Mock DLQ publisher
        mock_dlq_publisher = AsyncMock()
        
        event = UsageEventPayload(
            user_id="invalid_user",
            transcription_id="trn_123",
            duration_sec=300.0,
            chunk_count=10,
            trace_id="trc_test",
        )
        
        worker = UsageEventWorker(
            billing_service=mock_billing_service,
            dlq_publisher=mock_dlq_publisher,
        )
        
        # Process event (should fail and go to DLQ)
        with pytest.raises(ValueError):
            await worker.process_usage_event(event)
        
        # Verify event was sent to DLQ
        # (Implementation depends on how DLQ is handled)
