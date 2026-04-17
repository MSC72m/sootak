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

    chunk_min_sec: float = 15.0
    chunk_target_sec: float = 25.0
    chunk_max_sec: float = 40.0
    chunk_search_radius_sec: float = 6.0
    chunk_silence_noise_db: float = -38.0
    chunk_silence_min_duration_sec: float = 0.25

    asr_api_base_url: str = "https://api.openai.com/v1"
    asr_api_key: str = ""
    asr_model: str = "whisper-1"
    asr_timeout_sec: int = 120
    asr_provider: Literal["openai_whisper"] = "openai_whisper"
    asr_fallback_on_error: bool = False

    download_temp_dir: str = "/tmp"

    retention_raw_audio_days: int = 7
    retention_chunks_days: int = 3
    retention_outputs_days: int = 30
    ffmpeg_binary: str = "ffmpeg"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
