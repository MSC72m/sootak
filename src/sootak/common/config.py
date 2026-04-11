from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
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

    retention_raw_audio_days: int = 7
    retention_chunks_days: int = 3
    retention_outputs_days: int = 30


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
