import logging
from typing import cast

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncEngine

from sootak.app.api.error_handlers import register_error_handlers
from sootak.app.bootstrap.db import init_database
from sootak.modules.transcription.infrastructure.models import UploadSessionModel
from sootak.platform.storage.s3 import S3Storage


class _FakeConnection:
    def __init__(self) -> None:
        self.executed: list[str] = []

    async def execute(self, statement: object) -> None:
        self.executed.append(str(statement))


class _FakeConnectContext:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    async def __aenter__(self) -> _FakeConnection:
        return self._connection

    async def __aexit__(self, exc_type, exc, tb) -> None:
        del exc_type, exc, tb


class _FakeEngine:
    def __init__(self) -> None:
        self.connection = _FakeConnection()

    def connect(self) -> _FakeConnectContext:
        return _FakeConnectContext(self.connection)


class _FakeS3Client:
    def __init__(self, *, missing: bool) -> None:
        self.missing = missing
        self.created_buckets: list[str] = []
        self.head_calls: list[str] = []

    async def head_bucket(self, *, Bucket: str) -> None:
        self.head_calls.append(Bucket)
        if self.missing:
            from botocore.exceptions import ClientError

            raise ClientError({"Error": {"Code": "404"}}, "HeadBucket")

    async def create_bucket(self, *, Bucket: str) -> None:
        self.created_buckets.append(Bucket)


class _FakeClientContext:
    def __init__(self, client: _FakeS3Client) -> None:
        self._client = client

    async def __aenter__(self) -> _FakeS3Client:
        return self._client

    async def __aexit__(self, exc_type, exc, tb) -> None:
        del exc_type, exc, tb


class _FakeStorage(S3Storage):
    def __init__(self, *, missing: bool) -> None:
        self._settings = type("Settings", (), {"s3_bucket_name": "sootak-audio"})()
        self.client = _FakeS3Client(missing=missing)

    def _client_cm(self) -> _FakeClientContext:
        return _FakeClientContext(self.client)


@pytest.mark.asyncio
async def test_init_database_pings_database() -> None:
    engine = _FakeEngine()

    await init_database(cast(AsyncEngine, engine))

    assert engine.connection.executed == ["SELECT 1"]


@pytest.mark.asyncio
async def test_ensure_bucket_exists_creates_missing_bucket() -> None:
    storage = _FakeStorage(missing=True)

    await storage.ensure_bucket_exists()

    assert storage.client.head_calls == ["sootak-audio"]
    assert storage.client.created_buckets == ["sootak-audio"]


def test_unexpected_error_handler_logs_exception(caplog: pytest.LogCaptureFixture) -> None:
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("db auth blew up")

    with caplog.at_level(logging.ERROR):
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.get("/boom")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "unhandled request error" in caplog.text


def test_upload_session_model_allows_long_hosted_s3_multipart_ids() -> None:
    column_type = UploadSessionModel.__table__.c.multipart_upload_id.type
    assert isinstance(column_type, String)
    assert column_type.length == 1024
