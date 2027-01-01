from sootak.modules.clients.base.contracts import RequestStage
from sootak.modules.intelligence.domain.enums import IntelligenceOutputType
from sootak.modules.transcription.domain.enums import SourceChannel
from sootak.platform.queue.contracts import (
    build_adapter_bale_delivery_message,
    build_adapter_bale_media_ingest_message,
    build_adapter_bale_orchestrate_message,
    build_chunk_message,
    build_intelligence_run_message,
    build_prepare_message,
)


def test_build_prepare_message_contract_fields() -> None:
    message = build_prepare_message(
        transcription_id="trn_1",
        user_id="usr_1",
        source_channel=SourceChannel.WEB,
        audio_object_key="raw/2026/04/trn_1/input.wav",
        language_hint="fa",
        trace_id="trc_1",
        chunk_config={
            "min_sec": 15.0,
            "target_sec": 25.0,
            "max_sec": 40.0,
            "search_radius_sec": 6.0,
        },
    )

    assert message.type == "transcription.prepare.v1"
    assert message.idempotency_key == "transcription.prepare:trn_1"
    assert message.payload["transcription_id"] == "trn_1"


def test_build_chunk_message_contract_fields() -> None:
    message = build_chunk_message(
        transcription_id="trn_1",
        chunk_id="chk_1",
        chunk_index=3,
        chunk_object_key="chunks/2026/04/trn_1/000003.wav",
        core_start_sec=30.0,
        core_end_sec=40.0,
        decode_start_sec=29.25,
        decode_end_sec=40.0,
        boundary_after="silero_gap",
        language_hint=None,
        trace_id="trc_1",
    )

    assert message.type == "transcription.chunk.v2"
    assert message.idempotency_key == "transcription.chunk:chk_1"
    assert message.payload["chunk_index"] == 3


def test_build_adapter_bale_orchestrate_message_contract_fields() -> None:
    message = build_adapter_bale_orchestrate_message(
        transcription_id="trn_1",
        chat_id="chat_10",
        trace_id="trc_1",
        force=True,
    )
    assert message.type == "adapter.bale.orchestrate.v1"
    assert message.payload["chat_id"] == "chat_10"
    assert message.payload["force"] is True


def test_build_adapter_bale_delivery_message_contract_fields() -> None:
    message = build_adapter_bale_delivery_message(
        transcription_id="trn_1",
        chat_id="chat_10",
        stage=RequestStage.PROCESSING,
        progress_percentage=42,
        chunk_total=10,
        chunk_done=4,
        chunk_failed=0,
        partial_preview="preview",
        updated_at_iso="2026-04-22T10:00:00+00:00",
        trace_id="trc_1",
        force=False,
    )
    assert message.type == "adapter.bale.delivery.v1"
    assert message.payload["stage"] == "processing"
    assert message.payload["progress_percentage"] == 42


def test_build_adapter_bale_media_ingest_message_contract_fields() -> None:
    message = build_adapter_bale_media_ingest_message(
        chat_id="chat_10",
        file_id="file_10",
        filename="voice.ogg",
        file_size_bytes=1024,
        trace_id="trc_1",
    )
    assert message.type == "adapter.bale.media.ingest.v1"
    assert message.payload["chat_id"] == "chat_10"
    assert message.payload["file_id"] == "file_10"


def test_build_intelligence_run_message_contract_fields() -> None:
    message = build_intelligence_run_message(
        ai_run_id="air_1",
        transcription_id="trn_1",
        user_id="usr_1",
        output_type=IntelligenceOutputType.SUMMARY,
        mode="short",
        trace_id="trc_1",
    )

    assert message.type == "intelligence.run.v1"
    assert message.idempotency_key == "intelligence.run:air_1"
    assert message.payload["output_type"] == "summary"
    assert message.payload["mode"] == "short"
