from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class _SettingsMixinRoot(BaseSettings):
    """Shared root for the per-domain settings mixins (one model_config)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


class _AppSettingsMixin(_SettingsMixinRoot):
    app_name: str = "sootak"
    app_env: Literal["dev", "test", "prod"] = "dev"
    app_debug: bool = True
    log_level: str = "INFO"
    log_format: Literal["text", "json"] = "text"
    otel_exporter_otlp_endpoint: str = ""
    otel_traces_sampler_ratio: float = 1.0
    api_v1_prefix: str = "/v1"


class _DatabaseSettingsMixin(_SettingsMixinRoot):
    postgres_dsn: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/sootak",
    )


class _QueueSettingsMixin(_SettingsMixinRoot):
    rabbitmq_url: str = "amqp://admin:admin@localhost:5672/"
    queue_name_prepare: str = "q.transcription.prepare"
    queue_name_chunk: str = "q.transcription.chunk"
    queue_name_cleanup: str = "q.transcription.cleanup"
    queue_name_adapter_bale_orchestrate: str = "q.adapter.bale.orchestrate"
    queue_name_adapter_bale_delivery: str = "q.adapter.bale.delivery"
    queue_name_adapter_bale_media_ingest: str = "q.adapter.bale.media.ingest"
    queue_name_adapter_telegram_orchestrate: str = "q.adapter.telegram.orchestrate"
    queue_name_adapter_telegram_delivery: str = "q.adapter.telegram.delivery"
    queue_name_adapter_telegram_media_ingest: str = "q.adapter.telegram.media.ingest"
    queue_name_maintenance: str = "q.maintenance"
    queue_broker_qos: int = 100


class _WorkerSettingsMixin(_SettingsMixinRoot):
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
    task_retry_cleanup_max: int = 3


class _AsrLimiterSettingsMixin(_SettingsMixinRoot):
    asr_max_concurrent_requests: int = 2
    asr_rate_limit_enabled: bool = True
    asr_rate_limit_refresh_sec: int = 3
    asr_rate_limit_safety_factor: float = 1.0
    asr_estimated_tokens_per_mb: int = 25000
    asr_min_tokens_per_request: int = 200
    asr_global_rate_limit_enabled: bool = True


class _StorageSettingsMixin(_SettingsMixinRoot):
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


class _ChunkSettingsMixin(_SettingsMixinRoot):
    chunk_min_sec: float = 12.0
    chunk_target_sec: float = 30.0
    chunk_max_sec: float = 60.0
    chunk_search_radius_sec: float = 7.0


class _AsrCoreSettingsMixin(_SettingsMixinRoot):
    asr_api_base_url: str = "https://api.openai.com/v1"
    asr_api_key: str = ""
    asr_model: str = "whisper-1"
    asr_timeout_sec: int = 240
    asr_provider: Literal["openai_whisper", "scribe_v2", "whisper_cpp"] = "openai_whisper"
    asr_default_requests_per_minute: int = 500
    asr_default_tokens_per_minute: int = 500000
    asr_default_burst_requests: int = 20
    asr_ffprobe_binary: str = "ffprobe"


class _AsrFallbackSettingsMixin(_SettingsMixinRoot):
    asr_fallback_on_error: bool = False
    asr_secondary_provider: Literal["openai_whisper", "scribe_v2", "whisper_cpp", "none"] = (
        "openai_whisper"
    )
    asr_secondary_model: str = "whisper-1"
    asr_whisper_cpp_enabled: bool = False
    asr_whisper_cpp_url: str = "http://127.0.0.1:8178"
    asr_whisper_cpp_model: str = "ggml-large-v3-turbo.bin"
    asr_whisper_cpp_timeout_sec: float = 300.0


class _AsrRetrySettingsMixin(_SettingsMixinRoot):
    asr_transport_retry_attempts: int = 3
    asr_low_text_retry_enabled: bool = True
    asr_low_text_retry_attempts: int = 2
    asr_low_text_min_chunk_sec: float = 8.0
    asr_low_text_min_chars: int = 1


class _AsrPipelineSettingsMixin(_SettingsMixinRoot):
    asr_normalize_enabled: bool = True
    asr_ffmpeg_binary: str = "ffmpeg"
    asr_normalize_sample_rate: int = 16000
    asr_normalize_channels: int = 1
    asr_ffmpeg_timeout_sec: float = 3600.0
    asr_wav_scan_window_bytes: int = 4 * 1024 * 1024
    asr_speech_gate_enabled: bool = True
    asr_speech_gate_window_ms: int = 100
    asr_speech_gate_silence_rms: float = 0.002
    asr_speech_gate_window_rms: float = 0.003
    asr_speech_gate_window_peak: float = 0.02
    asr_speech_gate_strong_rms: float = 0.006
    asr_silero_vad_model_path: str = "models/silero-vad.onnx"
    asr_silero_vad_threshold: float = 0.50
    asr_silero_vad_exit_threshold: float = 0.35
    asr_silero_vad_min_speech_sec: float = 0.25
    asr_silero_vad_min_silence_sec: float = 0.25
    asr_silero_vad_speech_pad_sec: float = 0.15
    asr_silero_vad_merge_gap_sec: float = 0.30
    asr_forced_split_overlap_sec: float = 0.75


class _AsrCleanupSettingsMixin(_SettingsMixinRoot):
    asr_cleanup_enabled: bool = True
    asr_cleanup_model: str = ""
    asr_cleanup_temperature: float = 0.2
    asr_cleanup_language_policy: Literal["auto", "fa", "en"] = "auto"


class _AsrTextGenSettingsMixin(_SettingsMixinRoot):
    asr_dictionary_terms: str = ""
    asr_dictionary_prompt_max_chars: int = 900
    asr_snippets_json: str = "{}"
    asr_agent_enabled: bool = False
    asr_agent_name: str = ""


class _TextSettingsMixin(_SettingsMixinRoot):
    text_token_counter: Literal["tiktoken", "heuristic"] = "tiktoken"
    text_tiktoken_encoding: str = "cl100k_base"
    text_section_max_tokens: int = 12000
    text_section_overlap_tokens: int = 200
    text_heuristic_chars_per_token: float = 4.0


class _RedisSettingsMixin(_SettingsMixinRoot):
    redis_enabled: bool = False
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_db: int = 0
    redis_password: str = ""


class _BaleSettingsMixin(_SettingsMixinRoot):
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
    bale_max_upload_bytes: int = 100 * 1024 * 1024


class _TelegramSettingsMixin(_SettingsMixinRoot):
    telegram_bot_token: str = ""
    telegram_api_base_url: str = "https://api.telegram.org"
    telegram_api_file_base_url: str | None = None
    telegram_backend_api_base_url: str = "http://app:8000"
    telegram_backend_api_timeout_sec: float = 60.0
    telegram_ingress_poll_timeout_sec: int = 30
    telegram_ingress_update_batch_limit: int = 100
    telegram_orchestrate_poll_interval_sec: float = 2.5
    telegram_status_min_edit_interval_sec: float = 0.75
    telegram_miniapp_url: str = ""
    telegram_max_upload_bytes: int = 20 * 1024 * 1024
    telegram_internal_secret: str = ""


class _BillingSettingsMixin(_SettingsMixinRoot):
    billing_enabled: bool = True
    billing_welcome_credits: int = 100
    billing_low_balance_threshold: int = 50
    billing_transcription_cost_per_minute: int = 10
    billing_estimated_audio_bytes_per_sec: int = 4000
    billing_ai_summary_cost: int = 20
    billing_ai_translation_cost: int = 30
    billing_ai_tasks_cost: int = 25
    billing_ai_chapters_cost: int = 30
    billing_subscription_grace_period_days: int = 3
    billing_subscription_credits_expire_days: int = 30
    billing_topup_credits_expire_days: int = 365
    billing_welcome_credits_expire_days: int = 30
    billing_top_up_options: dict[int, int] = Field(
        default_factory=lambda: {100: 12000, 500: 55000, 1000: 100000}
    )
    billing_expire_credits_cron: str = "*/15 * * * *"
    billing_expire_subscriptions_cron: str = "*/30 * * * *"
    billing_expiration_warnings_cron: str = "0 9 * * *"
    auth_token_cleanup_cron: str = "0 3 * * *"
    billing_reconcile_pending_cron: str = "*/5 * * * *"


class _PaymentSettingsMixin(_SettingsMixinRoot):
    zarinpal_merchant_id: str = ""
    zarinpal_sandbox: bool = True
    zarinpal_callback_url: str = ""
    payment_timeout_sec: int = 900
    payment_circuit_breaker_threshold: int = 5
    payment_circuit_breaker_timeout_sec: int = 60
    payment_pending_timeout_min: int = 30
    fx_usd_to_irr: float = 200000.0
    payment_gateway_fee_percent: float = 0.0


class _AuthSettingsMixin(_SettingsMixinRoot):
    jwt_secret: str = "change-me-in-production"
    jwt_expiration_hours: int = 24
    miniapp_init_data_max_age_sec: int = 300
    internal_admin_secret: str = ""


class _BillingWorkerSettingsMixin(_SettingsMixinRoot):
    queue_name_billing_notifications: str = "q.billing.notifications"
    queue_name_intelligence_run: str = "q.intelligence.run"
    billing_worker_concurrency: int = 10
    billing_worker_retry_max: int = 3
    billing_worker_retry_delay_sec: float = 1.0


class _MetricsSettingsMixin(_SettingsMixinRoot):
    metrics_db_enabled: bool = True
    prometheus_token: str = ""
    metrics_flush_interval_sec: int = 10
    metrics_queue_maxsize: int = 10000


class _RetentionSettingsMixin(_SettingsMixinRoot):
    download_temp_dir: str = "/tmp"
    retention_raw_audio_days: int = 7
    retention_chunks_days: int = 3
    retention_outputs_days: int = 30
    ffmpeg_binary: str = "ffmpeg"


class _AiSettingsMixin(_SettingsMixinRoot):
    ai_api_key: str = ""
    ai_api_base_url: str = "https://api.openai.com/v1"
    ai_model: str = "gpt-4o-mini"
    ai_timeout_sec: int = 120
    ai_max_retries: int = 3
    ai_max_tool_turns: int = 8

class Settings(_AppSettingsMixin, _DatabaseSettingsMixin, _QueueSettingsMixin, _WorkerSettingsMixin, _AsrLimiterSettingsMixin, _StorageSettingsMixin, _ChunkSettingsMixin, _AsrCoreSettingsMixin, _AsrFallbackSettingsMixin, _AsrRetrySettingsMixin, _AsrPipelineSettingsMixin, _AsrCleanupSettingsMixin, _AsrTextGenSettingsMixin, _TextSettingsMixin, _RedisSettingsMixin, _BaleSettingsMixin, _TelegramSettingsMixin, _BillingSettingsMixin, _PaymentSettingsMixin, _AuthSettingsMixin, _BillingWorkerSettingsMixin, _MetricsSettingsMixin, _RetentionSettingsMixin, _AiSettingsMixin, BaseSettings):
    """All settings fields, grouped by domain in the mixins above."""

    # Explicit re-declaration is load-bearing: Settings also inherits
    # BaseSettings directly (last base), whose defaults would otherwise win
    # the config merge (extra="forbid", no env_file).
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


# --------------------------------------------------------------------------- #
# Startup configuration/secret validation (Req 11.1)
#
# The app ships working *defaults* for every field so it boots for local dev,
# but those defaults are insecure placeholders (``change-me-in-production``,
# ``minioadmin``, ``admin:admin``, ``postgres:postgres``, empty gateway/bot
# secrets). In a real deployment those must be overridden. ``validate_critical_config``
# collects every such problem and raises a single clear error so a misconfigured
# production deploy FAILS FAST at startup instead of appearing healthy and then
# breaking deep inside a money/auth flow (audit F1/A4/A3).
# --------------------------------------------------------------------------- #

INSECURE_JWT_SECRET = "change-me-in-production"
INSECURE_S3_CREDENTIAL = "minioadmin"


class ConfigValidationError(RuntimeError):
    """Raised at startup when critical configuration/secrets are missing or insecure.

    ``problems`` is the full list of individual issues so operators can fix
    everything in one pass instead of discovering them one restart at a time.
    """

    def __init__(self, problems: list[str]) -> None:
        self.problems = list(problems)
        joined = "\n  - ".join(self.problems)
        super().__init__(
            "Critical configuration validation failed "
            f"({len(self.problems)} problem(s)):\n  - {joined}"
        )


def _missing_problem(value: str, message: str) -> str | None:
    return message if not value.strip() else None


def _jwt_problem(settings: Settings) -> str | None:
    if not settings.jwt_secret.strip() or settings.jwt_secret == INSECURE_JWT_SECRET:
        return (
            "jwt_secret uses the insecure default 'change-me-in-production' "
            "(or is empty); set a strong JWT_SECRET — sessions are forgeable otherwise."
        )
    return None


def _admin_secret_problem(settings: Settings) -> str | None:
    admin_secret = settings.internal_admin_secret.strip()
    if not admin_secret or len(admin_secret) < 16 or admin_secret.lower() == INSECURE_JWT_SECRET:
        return (
            "internal_admin_secret is empty or too short/weak; set a strong "
            "INTERNAL_ADMIN_SECRET (at least 16 characters) — /v1/internal/admin/* "
            "fails closed without it and would otherwise be forgeable."
        )
    return None


def _postgres_problem(settings: Settings) -> str | None:
    if "postgres:postgres@" in settings.postgres_dsn:
        return "postgres_dsn uses the default 'postgres:postgres' credentials; set a secure POSTGRES_DSN."
    return None


def _rabbitmq_problem(settings: Settings) -> str | None:
    if "admin:admin@" in settings.rabbitmq_url:
        return "rabbitmq_url uses the default 'admin:admin' credentials; set a secure RABBITMQ_URL."
    return None


def _s3_problem(settings: Settings) -> str | None:
    if settings.s3_access_key_id == INSECURE_S3_CREDENTIAL or settings.s3_secret_access_key == INSECURE_S3_CREDENTIAL:
        return (
            "S3/object storage uses the default 'minioadmin' credentials; "
            "set S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY."
        )
    return None


def collect_critical_config_problems(settings: Settings) -> list[str]:
    """Return every critical config/secret problem for ``settings`` (env-aware).

    Insecure defaults are only *enforced* when ``app_env == "prod"``; dev/test
    environments deliberately run on the placeholder defaults. The Zarinpal
    merchant id is required only when the gateway is not in sandbox mode.
    """
    if settings.app_env != "prod":
        return []
    # NOTE: zarinpal_merchant_id is required for BOTH sandbox and live: the
    # compose defaults previously shipped an empty merchant id with sandbox
    # enabled, so a "production" stack silently ran against Zarinpal's sandbox
    # and every real payment failed without any startup warning.
    checks = [
        _jwt_problem(settings),
        _admin_secret_problem(settings),
        _missing_problem(
            settings.bale_bot_token,
            "bale_bot_token is empty; set BALE_BOT_TOKEN "
            "(the internal bale-token auth degrades to an empty shared secret otherwise).",
        ),
        _missing_problem(
            settings.zarinpal_merchant_id,
            "zarinpal_merchant_id is empty; set ZARINPAL_MERCHANT_ID "
            "(required for sandbox and live payments).",
        ),
        _missing_problem(
            settings.zarinpal_callback_url,
            "zarinpal_callback_url is empty; set ZARINPAL_CALLBACK_URL "
            "(the gateway cannot return users to the mini-app otherwise).",
        ),
        _missing_problem(
            settings.bale_payment_provider_token,
            "bale_payment_provider_token is empty; set BALE_PAYMENT_PROVIDER_TOKEN "
            "(Bale-wallet invoices/pre-checkout cannot be honored otherwise).",
        ),
        _postgres_problem(settings),
        _rabbitmq_problem(settings),
        _s3_problem(settings),
    ]
    return [problem for problem in checks if problem is not None]

def validate_critical_config(settings: Settings | None = None) -> None:
    """Fail fast when critical configuration/secrets are missing or insecure.

    Call this at application startup. Raises :class:`ConfigValidationError` with
    every problem when running under ``app_env=prod`` with insecure defaults;
    a no-op in dev/test.
    """
    problems = collect_critical_config_problems(settings if settings is not None else get_settings())
    if problems:
        raise ConfigValidationError(problems)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
