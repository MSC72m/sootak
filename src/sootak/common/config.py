from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "sootak"
    app_env: Literal["dev", "test", "prod"] = "dev"
    app_debug: bool = True
    api_v1_prefix: str = "/v1"

    postgres_dsn: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/sootak",
    )

    rabbitmq_url: str = "amqp://admin:admin@localhost:5672/"
    queue_name_prepare: str = "q.transcription.prepare"
    queue_name_chunk: str = "q.transcription.chunk"
    queue_name_adapter_bale_orchestrate: str = "q.adapter.bale.orchestrate"
    queue_name_adapter_bale_delivery: str = "q.adapter.bale.delivery"
    queue_name_adapter_bale_media_ingest: str = "q.adapter.bale.media.ingest"
    queue_broker_qos: int = 100

    worker_processes: int = 8
    worker_max_async_tasks: int = 50
    worker_max_prefetch: int = 200
    worker_prepare_io_fanout: int = 40
    worker_prepare_upload_fanout: int = 12
    worker_prepare_export_workers: int = 8
    worker_chunk_order_enforced: bool = False
    worker_chunk_turn_wait_timeout_sec: float = 240.0
    worker_chunk_turn_poll_interval_sec: float = 0.25
    worker_chunk_orphan_recovery_enabled: bool = True
    worker_chunk_orphan_recovery_age_sec: float = 180.0
    worker_internal_message_recovery_age_sec: float = 180.0

    task_retry_prepare_max: int = 5
    task_retry_chunk_max: int = 7

    s3_bucket_name: str = "voice-messages"
    s3_region: str = "us-east-1"
    s3_access_key_id: str = "minioadmin"
    s3_secret_access_key: str = "minioadmin"
    s3_endpoint_url: str = "http://localhost:9000"
    s3_addressing_style: Literal["path", "virtual"] = "path"
    s3_connect_timeout_sec: int = 30
    s3_read_timeout_sec: int = 600
    s3_retries_max_attempts: int = 3
    s3_upload_multipart_threshold_mb: int = 8
    s3_upload_multipart_chunksize_mb: int = 8
    s3_upload_max_concurrency: int = 10
    s3_max_upload_parts: int = 10000
    s3_presign_expire_sec: int = 3600
    s3_bootstrap_bucket_on_startup: bool = False

    chunk_min_sec: float = 10.0
    chunk_target_sec: float = 15.0
    chunk_max_sec: float = 40.0
    chunk_search_radius_sec: float = 7.0
    chunk_silence_noise_db: float = -38.0
    chunk_silence_min_duration_sec: float = 0.25

    asr_api_base_url: str = "https://api.openai.com/v1"
    asr_api_key: str = ""
    asr_model: str = "scribe_v2"
    asr_timeout_sec: int = 120
    asr_provider: Literal["openai_whisper", "scribe_v2"] = "openai_whisper"
    asr_fallback_on_error: bool = False
    asr_rate_limit_enabled: bool = True
    asr_rate_limit_refresh_sec: int = 3
    asr_default_requests_per_minute: int = 500
    asr_default_tokens_per_minute: int = 500000
    asr_default_burst_requests: int = 20
    asr_rate_limit_safety_factor: float = 1.0
    asr_estimated_tokens_per_mb: int = 25000
    asr_min_tokens_per_request: int = 200
    asr_global_rate_limit_enabled: bool = True
    asr_low_text_retry_enabled: bool = True
    asr_low_text_retry_attempts: int = 2
    asr_low_text_min_chunk_sec: float = 8.0
    asr_low_text_min_chars: int = 1

    redis_enabled: bool = False
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_db: int = 0
    redis_password: str = ""

    bale_bot_token: str = ""
    bale_api_base_url: str = "https://tapi.bale.ai"
    bale_api_file_base_url: str | None = None
    bale_backend_api_base_url: str = "http://app:8000"
    bale_backend_api_timeout_sec: float = 60.0
    bale_backend_retry_max_attempts: int = 3
    bale_backend_retry_base_delay_sec: float = 0.2
    bale_backend_retry_max_delay_sec: float = 2.0
    bale_ingress_poll_timeout_sec: int = 30
    bale_ingress_update_batch_limit: int = 100
    bale_orchestrate_poll_interval_sec: float = 2.5
    bale_status_min_edit_interval_sec: float = 0.75
    bale_delivery_retry_max: int = 3
    bale_delivery_retry_base_delay_sec: float = 0.75
    bale_delivery_retry_max_delay_sec: float = 5.0
    bale_delivery_flush_interval_sec: float = 0.9
    bale_delivery_flush_claim_ttl_sec: int = 2
    bale_miniapp_url: str = ""
    bale_media_download_timeout_sec: float = 600.0
    bale_media_download_retries: int = 4
    bale_payment_provider_token: str = ""
    bale_confirmation_timeout_sec: int = 300  # 5 minutes default for cost confirmation
    bale_ai_result_poll_interval_sec: float = 2.0
    bale_ai_result_poll_timeout_sec: float = 45.0

    # Billing configuration
    billing_enabled: bool = True
    billing_welcome_credits: int = 100
    billing_low_balance_threshold: int = 50
    billing_transcription_cost_per_minute: int = 10
    billing_ai_summary_cost: int = 20
    billing_ai_translation_cost: int = 30
    billing_ai_tasks_cost: int = 25
    billing_subscription_grace_period_days: int = 3
    billing_subscription_credits_expire_days: int = 30
    billing_topup_credits_expire_days: int = 365
    billing_welcome_credits_expire_days: int = 30

    # Payment gateway configuration
    zarinpal_merchant_id: str = ""
    zarinpal_sandbox: bool = True
    zarinpal_callback_url: str = ""
    payment_timeout_sec: int = 900
    payment_circuit_breaker_threshold: int = 5
    payment_circuit_breaker_timeout_sec: int = 60

    # Auth configuration
    jwt_secret: str = "change-me-in-production"
    jwt_expiration_hours: int = 24
    miniapp_init_data_max_age_sec: int = 300

    # Queue configuration for billing
    queue_name_billing_usage: str = "q.billing.usage"
    queue_name_billing_process: str = "q.billing.process"
    queue_name_billing_notifications: str = "q.billing.notifications"
    queue_name_intelligence_run: str = "q.intelligence.run"
    billing_worker_concurrency: int = 10
    billing_worker_retry_max: int = 3
    billing_worker_retry_delay_sec: float = 1.0

    metrics_db_enabled: bool = True
    metrics_flush_interval_sec: int = 10
    metrics_queue_maxsize: int = 10000

    download_temp_dir: str = "/tmp"

    retention_raw_audio_days: int = 7
    retention_chunks_days: int = 3
    retention_outputs_days: int = 30
    ffmpeg_binary: str = "ffmpeg"

    # AI client configuration
    ai_api_key: str = ""
    ai_api_base_url: str = "https://api.openai.com/v1"
    ai_model: str = "gpt-4o-mini"
    ai_timeout_sec: int = 120
    ai_max_retries: int = 3
    ai_max_tool_turns: int = 8


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
