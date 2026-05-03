"""Tests for real-time credit deduction display in Bale status formatter."""

import pytest
from datetime import datetime, UTC

from sootak.modules.clients.base.contracts import RequestStage, RequestStatusView
from sootak.modules.clients.bale.formatter import BaleStatusFormatter


class TestCreditDeductionDisplay:
    """Test credit deduction display in status cards."""

    def test_no_credits_shown_during_upload(self):
        """Credits should not be shown during upload stage."""
        view = RequestStatusView(
            transcription_id="trn_test",
            stage=RequestStage.UPLOADING,
            progress_percentage=0,
            chunk_total=10,
            chunk_done=0,
            chunk_failed=0,
            partial_preview=None,
            updated_at_iso=datetime.now(UTC).isoformat(),
        )
        
        formatter = BaleStatusFormatter()
        text, _ = formatter.render_status_card(view=view)
        
        assert "اعتبار مصرف شده" not in text

    def test_no_credits_shown_when_queued(self):
        """Credits should not be shown when queued with no chunks processed."""
        view = RequestStatusView(
            transcription_id="trn_test",
            stage=RequestStage.QUEUED,
            progress_percentage=0,
            chunk_total=10,
            chunk_done=0,
            chunk_failed=0,
            partial_preview=None,
            updated_at_iso=datetime.now(UTC).isoformat(),
        )
        
        formatter = BaleStatusFormatter()
        text, _ = formatter.render_status_card(view=view)
        
        assert "اعتبار مصرف شده" not in text

    def test_credits_shown_during_processing(self):
        """Credits should be shown as chunks are processed."""
        view = RequestStatusView(
            transcription_id="trn_test",
            stage=RequestStage.PROCESSING,
            progress_percentage=50,
            chunk_total=10,
            chunk_done=5,
            chunk_failed=0,
            partial_preview="test text",
            updated_at_iso=datetime.now(UTC).isoformat(),
        )
        
        formatter = BaleStatusFormatter()
        text, _ = formatter.render_status_card(view=view)
        
        # Should show credits used
        assert "اعتبار مصرف شده" in text
        # Should show approximate minutes
        assert "دقیقه" in text

    def test_credits_shown_on_completion(self):
        """Credits should show final total on completion."""
        view = RequestStatusView(
            transcription_id="trn_test",
            stage=RequestStage.COMPLETED,
            progress_percentage=100,
            chunk_total=10,
            chunk_done=10,
            chunk_failed=0,
            partial_preview="test text",
            updated_at_iso=datetime.now(UTC).isoformat(),
        )
        
        formatter = BaleStatusFormatter()
        text, _ = formatter.render_status_card(view=view)
        
        # Should show credits used
        assert "اعتبار مصرف شده" in text
        # Should show approximate minutes
        assert "دقیقه" in text

    def test_credit_calculation_accuracy(self):
        """Test that credit calculation is reasonably accurate."""
        formatter = BaleStatusFormatter()
        
        # Test with 5 chunks done (estimated 150 seconds = 2.5 minutes)
        # At 10 credits per minute, should be 25 credits
        credits, minutes = formatter._calculate_credits_used(
            chunk_done=5,
            chunk_total=10,
            stage=RequestStage.PROCESSING,
        )
        
        assert credits == 25
        assert minutes == 2.5

    def test_credit_calculation_on_completion(self):
        """Test that completion uses total chunks for calculation."""
        formatter = BaleStatusFormatter()
        
        # On completion, should use chunk_total
        credits, minutes = formatter._calculate_credits_used(
            chunk_done=10,
            chunk_total=10,
            stage=RequestStage.COMPLETED,
        )
        
        # 10 chunks * 30 seconds = 300 seconds = 5 minutes
        # 5 minutes * 10 credits/minute = 50 credits
        assert credits == 50
        assert minutes == 5.0

    def test_credit_display_format(self):
        """Test that credit display format is correct."""
        view = RequestStatusView(
            transcription_id="trn_test",
            stage=RequestStage.PROCESSING,
            progress_percentage=50,
            chunk_total=10,
            chunk_done=5,
            chunk_failed=0,
            partial_preview="test text",
            updated_at_iso=datetime.now(UTC).isoformat(),
        )
        
        formatter = BaleStatusFormatter()
        text, _ = formatter.render_status_card(view=view)
        
        # Should match format: "اعتبار مصرف شده: X (~Y دقیقه)"
        assert "اعتبار مصرف شده:" in text
        assert "~" in text
        assert "دقیقه)" in text

    def test_no_credits_for_zero_chunks(self):
        """Test that no credits are shown when no chunks are processed."""
        formatter = BaleStatusFormatter()
        
        credits, minutes = formatter._calculate_credits_used(
            chunk_done=0,
            chunk_total=10,
            stage=RequestStage.PROCESSING,
        )
        
        assert credits == 0
        assert minutes == 0.0

    def test_credits_update_as_chunks_complete(self):
        """Test that credits increase as more chunks complete."""
        formatter = BaleStatusFormatter()
        
        # 1 chunk done
        credits_1, _ = formatter._calculate_credits_used(
            chunk_done=1,
            chunk_total=10,
            stage=RequestStage.PROCESSING,
        )
        
        # 5 chunks done
        credits_5, _ = formatter._calculate_credits_used(
            chunk_done=5,
            chunk_total=10,
            stage=RequestStage.PROCESSING,
        )
        
        # 10 chunks done
        credits_10, _ = formatter._calculate_credits_used(
            chunk_done=10,
            chunk_total=10,
            stage=RequestStage.PROCESSING,
        )
        
        # Credits should increase
        assert credits_1 < credits_5 < credits_10

    def test_partial_available_shows_credits(self):
        """Test that partial available stage shows credits."""
        view = RequestStatusView(
            transcription_id="trn_test",
            stage=RequestStage.PARTIAL_AVAILABLE,
            progress_percentage=75,
            chunk_total=10,
            chunk_done=7,
            chunk_failed=0,
            partial_preview="test text",
            updated_at_iso=datetime.now(UTC).isoformat(),
        )
        
        formatter = BaleStatusFormatter()
        text, _ = formatter.render_status_card(view=view)
        
        # Should show credits used
        assert "اعتبار مصرف شده" in text

    def test_failed_stage_shows_credits_for_completed_chunks(self):
        """Test that failed stage shows credits for completed chunks."""
        view = RequestStatusView(
            transcription_id="trn_test",
            stage=RequestStage.FAILED,
            progress_percentage=100,
            chunk_total=10,
            chunk_done=5,
            chunk_failed=5,
            partial_preview=None,
            updated_at_iso=datetime.now(UTC).isoformat(),
        )
        
        formatter = BaleStatusFormatter()
        text, _ = formatter.render_status_card(view=view)
        
        # Should show credits for completed chunks
        assert "اعتبار مصرف شده" in text

    def test_canceled_stage_shows_credits_for_completed_chunks(self):
        """Test that canceled stage shows credits for completed chunks."""
        view = RequestStatusView(
            transcription_id="trn_test",
            stage=RequestStage.CANCELED,
            progress_percentage=100,
            chunk_total=10,
            chunk_done=3,
            chunk_failed=0,
            partial_preview=None,
            updated_at_iso=datetime.now(UTC).isoformat(),
        )
        
        formatter = BaleStatusFormatter()
        text, _ = formatter.render_status_card(view=view)
        
        # Should show credits for completed chunks
        assert "اعتبار مصرف شده" in text
