"""Smoke test for the real Docker-backed test harness (spec Req 10.1).

Verifies that the harness can:

* boot ephemeral Postgres, RabbitMQ, Redis and MinIO containers,
* apply Alembic migrations to the ephemeral Postgres, and
* perform a trivial round-trip against each service — including a real DB
  write/read inside the per-test transactional session.

Demo (from tasks.md): ``pytest -m integration`` boots real services and passes.
"""

from __future__ import annotations

import io
import uuid

import pytest
from sqlalchemy import text


pytestmark = pytest.mark.integration


async def test_postgres_migrated_round_trip(harness_db_session):
    """Migrations applied + a trivial DB write/read round-trip."""
    # 1) Migrations were applied: alembic stamped concrete head revision(s).
    #    The repo currently has multiple branch heads, so expect >= 1 row.
    revisions = (
        (await harness_db_session.execute(text("SELECT version_num FROM alembic_version")))
        .scalars()
        .all()
    )
    assert revisions, "alembic_version should contain head revision(s) after migrations"

    # 2) Trivial round-trip within the transactional (rolled-back) session.
    await harness_db_session.execute(
        text("CREATE TEMPORARY TABLE _harness_smoke (id INT PRIMARY KEY, note TEXT)")
    )
    token = uuid.uuid4().hex
    await harness_db_session.execute(
        text("INSERT INTO _harness_smoke (id, note) VALUES (:id, :note)"),
        {"id": 1, "note": token},
    )
    fetched = (
        await harness_db_session.execute(
            text("SELECT note FROM _harness_smoke WHERE id = :id"), {"id": 1}
        )
    ).scalar_one()
    assert fetched == token


def test_rabbitmq_publish_consume(rabbitmq):
    """Publish then consume a message against the ephemeral RabbitMQ."""
    import pika

    connection = pika.BlockingConnection(rabbitmq.connection_params())
    try:
        channel = connection.channel()
        queue_name = f"harness.smoke.{uuid.uuid4().hex}"
        channel.queue_declare(queue=queue_name, durable=False, auto_delete=True)

        payload = b"harness-ping"
        channel.basic_publish(exchange="", routing_key=queue_name, body=payload)

        method, _properties, body = channel.basic_get(queue=queue_name, auto_ack=True)
        assert method is not None, "expected a message to be available"
        assert body == payload

        channel.queue_delete(queue=queue_name)
    finally:
        connection.close()


def test_redis_set_get(redis):
    """Set then get a key against the ephemeral Redis."""
    import redis as redis_lib

    client = redis_lib.Redis(host=redis.host, port=redis.port, db=0)
    try:
        assert client.ping() is True
        key = f"harness:smoke:{uuid.uuid4().hex}"
        client.set(key, "pong", ex=30)
        assert client.get(key) == b"pong"
        client.delete(key)
    finally:
        client.close()


def test_minio_put_get_object(minio):
    """Create a bucket, put then get an object against the ephemeral MinIO."""
    from minio import Minio

    client = Minio(
        minio.endpoint,
        access_key=minio.access_key,
        secret_key=minio.secret_key,
        secure=minio.secure,
    )

    bucket = f"harness-smoke-{uuid.uuid4().hex[:12]}"
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)

    payload = b"harness-object-body"
    object_name = "smoke.txt"
    client.put_object(
        bucket,
        object_name,
        data=io.BytesIO(payload),
        length=len(payload),
        content_type="text/plain",
    )

    response = client.get_object(bucket, object_name)
    try:
        assert response.read() == payload
    finally:
        response.close()
        response.release_conn()

    # Cleanup: remove object + bucket so the ephemeral server stays tidy.
    client.remove_object(bucket, object_name)
    client.remove_bucket(bucket)
