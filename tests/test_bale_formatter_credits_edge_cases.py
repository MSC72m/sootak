"""Additional edge case tests for credit deduction display."""

import pytest
from datetime import datetime, UTC
from unittest.mock import patch

from sootak.modules.clients.base.contracts import RequestStage, RequestStatusView
from sootak.modules.clients.bale.formatter import BaleStatusFormatter


class TestCreditDeductionEdgeCases:
    """Test edge cases for credit deduction display."""

    def test_credits_with_different_cost_per_minute(self):
        """Test that credit calculation respects configured cost per minute."""
        formatter = BaleStatusFormatter()
        
        # Mock different cost per minute
        with patch('sootak.modules.clients.bale.formatter.get_settings') as mock_settings:
            mock_settings.return_value.billing_transcription_cost_per_minute = 20
            
            # 5 chunks = 150 seconds = 2.5 minutes
            # At 20 credits per minute, should be 50 credits
            credits, minutes = formatter._calculate_credits_used(
                chunk_done=5,
                chunk_total=10,
                stage=RequestStage.PROCESSING,
            )
            
            assert credits == 50
            assert minutes == 2.5

    def test_credits_display_position_in_card(self):
        """Test that credits are displayed in the correct position."""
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
        
        lines = text.split('\n')
        
        # Should have: title, status, progress, chunks, credits, updated
        assert len(lines) == 6
        
        # Credits should be after chunks and before updated
        assert "چانک ها" in lines[3]
        assert "اعتبار مصرف شده" in lines[4]
        assert "بروزرسانی" in lines[5]

    def test_credits_not_shown_for_failed_with_zero_chunks(self):
        """Test that no credits shown for failed job with no completed chunks."""
        view = RequestStatusView(
            transcription_id="trn_test",
            stage=RequestStage.FAILED,
            progress_percentage=100,
            chunk_total=10,
            chunk_done=0,
            chunk_failed=10,
            partial_preview=None,
            updated_at_iso=datetime.now(UTC).isoformat(),
        )
        
        formatter = BaleStatusFormatter()
        text, _ = formatter.render_status_card(view=view)
        
        # Should not show credits
        assert "اعتبار مصرف شده" not in text

    def test_credits_shown_for_canceled_with_some_chunks(self):
        """Test that credits shown for canceled job with some completed chunks."""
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
        # Should show 3 chunks * 30 sec = 90 sec = 1.5 min
        assert "1.5" in text

    def test_large_number_of_chunks(self):
        """Test credit calculation with large number of chunks."""
        formatter = BaleStatusFormatter()
        
        # 100 chunks = 3000 seconds = 50 minutes
        # At 10 credits per minute, should be 500 credits
        credits, minutes = formatter._calculate_credits_used(
            chunk_done=100,
            chunk_total=100,
            stage=RequestStage.COMPLETED,
        )
        
        assert credits == 500
        assert minutes == 50.0

    def test_single_chunk(self):
        """Test credit calculation with single chunk."""
        formatter = BaleStatusFormatter()
        
        # 1 chunk = 30 seconds = 0.5 minutes
        # At 10 credits per minute, should be 5 credits
        credits, minutes = formatter._calculate_credits_used(
            chunk_done=1,
            chunk_total=1,
            stage=RequestStage.COMPLETED,
        )
        
        assert credits == 5
        assert minutes == 0.5

    def test_partial_chunk_completion(self):
        """Test credit calculation with partial chunk completion."""
        formatter = BaleStatusFormatter()
        
        # 3 out of 10 chunks done
        credits, minutes = formatter._calculate_credits_used(
            chunk_done=3,
            chunk_total=10,
            stage=RequestStage.PROCESSING,
        )
        
        # 3 chunks * 30 sec = 90 sec = 1.5 minutes
        # At 10 credits per minute, should be 15 credits
        assert credits == 15
        assert minutes == 1.5

    def test_completed_uses_total_not_done(self):
        """Test that completed stage uses chunk_total, not chunk_done."""
        formatter = BaleStatusFormatter()
        
        # Completed with all chunks done
        credits_all, _ = formatter._calculate_credits_used(
            chunk_done=10,
            chunk_total=10,
            stage=RequestStage.COMPLETED,
        )
        
        # Completed with chunk_done less than total (shouldn't happen but test it)
        credits_partial, _ = formatter._calculate_credits_used(
            chunk_done=8,
            chunk_total=10,
            stage=RequestStage.COMPLETED,
        )
        
        # Both should use chunk_total
        assert credits_all == credits_partial == 50

    def test_markup_buttons_unchanged(self):
        """Test that credit display doesn't affect markup buttons."""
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
        _, markup = formatter.render_status_card(view=view)
        
        # Should have refresh and cancel buttons
        assert len(markup.rows) == 2
        assert markup.rows[0][0].label == "بروزرسانی وضعیت"
        assert markup.rows[1][0].label == "لغو درخواست"

    def test_credits_format_with_decimal_minutes(self):
        """Test that decimal minutes are formatted correctly."""
        view = RequestStatusView(
            transcription_id="trn_test",
            stage=RequestStage.PROCESSING,
            progress_percentage=30,
            chunk_total=10,
            chunk_done=3,
            chunk_failed=0,
            partial_preview="test text",
            updated_at_iso=datetime.now(UTC).isoformat(),
        )
        
        formatter = BaleStatusFormatter()
        text, _ = formatter.render_status_card(view=view)
        
        # Should show 1.5 minutes with one decimal place
        assert "~1.5 دقیقه" in text

    def test_credits_shown_for_all_processing_stages(self):
        """Test that credits are shown for all processing-related stages."""
        formatter = BaleStatusFormatter()
        
        processing_stages = [
            RequestStage.PROCESSING,
            RequestStage.PARTIAL_AVAILABLE,
            RequestStage.COMPLETED,
            RequestStage.FAILED,
            RequestStage.CANCELED,
        ]
        
        for stage in processing_stages:
            view = RequestStatusView(
                transcription_id="trn_test",
                stage=stage,
                progress_percentage=50,
                chunk_total=10,
                chunk_done=5,
                chunk_failed=0,
                partial_preview="test text" if stage != RequestStage.FAILED else None,
                updated_at_iso=datetime.now(UTC).isoformat(),
            )
            
            text, _ = formatter.render_status_card(view=view)
            
            # All should show credits when chunks are done
            assert "اعتبار مصرف شده" in text, f"Credits not shown for {stage}"
