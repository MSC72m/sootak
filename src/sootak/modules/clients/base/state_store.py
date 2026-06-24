from abc import ABC, abstractmethod
import base64
import json

from sootak.modules.clients.base.contracts import AdapterStateStorePort
from sootak.platform.redis.client import RedisClient


class BaseAdapterStateStore(AdapterStateStorePort, ABC):
    def __init__(self, *, namespace: str = "adapter_state", ttl_sec: int = 86400) -> None:
        self._namespace = namespace
        self._ttl_sec = ttl_sec

    def _build_key(self, *, platform: str, chat_id: str, transcription_id: str, field: str) -> str:
        return f"{self._namespace}:{platform}:{chat_id}:{transcription_id}:{field}"

    @abstractmethod
    async def _get_value(self, *, key: str) -> str | None: ...

    @abstractmethod
    async def _set_value(self, *, key: str, value: str, ttl_sec: int) -> None: ...

    async def get_status_message_id(self, *, platform: str, chat_id: str, transcription_id: str) -> str | None:
        return await self._get_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="status_message_id",
            )
        )

    async def set_status_message_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        message_id: str,
    ) -> None:
        await self._set_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="status_message_id",
            ),
            value=message_id,
            ttl_sec=self._ttl_sec,
        )

    async def get_last_render_hash(self, *, platform: str, chat_id: str, transcription_id: str) -> str | None:
        return await self._get_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="last_render_hash",
            )
        )

    async def set_last_render_hash(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        render_hash: str,
    ) -> None:
        await self._set_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="last_render_hash",
            ),
            value=render_hash,
            ttl_sec=self._ttl_sec,
        )

    async def get_last_edit_ts(self, *, platform: str, chat_id: str, transcription_id: str) -> float | None:
        raw_value = await self._get_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="last_edit_ts",
            )
        )
        if raw_value is None:
            return None
        try:
            return float(raw_value)
        except ValueError:
            return None

    async def set_last_edit_ts(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        timestamp_sec: float,
    ) -> None:
        await self._set_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="last_edit_ts",
            ),
            value=str(timestamp_sec),
            ttl_sec=self._ttl_sec,
        )

    async def get_active_transcription_id(self, *, platform: str, chat_id: str) -> str | None:
        return await self._get_value(
            key=f"{self._namespace}:{platform}:{chat_id}:active_transcription_id"
        )

    async def set_active_transcription_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
    ) -> None:
        await self._set_value(
            key=f"{self._namespace}:{platform}:{chat_id}:active_transcription_id",
            value=transcription_id,
            ttl_sec=self._ttl_sec,
        )

    async def clear_active_transcription_id(self, *, platform: str, chat_id: str) -> None:
        await self._set_value(
            key=f"{self._namespace}:{platform}:{chat_id}:active_transcription_id",
            value="",
            ttl_sec=1,
        )

    async def get_recent_last_transcription_id(self, *, platform: str, chat_id: str) -> str | None:
        return await self._get_value(
            key=f"{self._namespace}:{platform}:{chat_id}:recent_last_transcription_id"
        )

    async def set_recent_last_transcription_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
    ) -> None:
        await self._set_value(
            key=f"{self._namespace}:{platform}:{chat_id}:recent_last_transcription_id",
            value=transcription_id,
            ttl_sec=self._ttl_sec,
        )

    async def get_transcription_chat_id(self, *, platform: str, transcription_id: str) -> str | None:
        return await self._get_value(
            key=f"{self._namespace}:{platform}:{transcription_id}:chat_id"
        )

    async def set_transcription_chat_id(
        self,
        *,
        platform: str,
        transcription_id: str,
        chat_id: str,
    ) -> None:
        await self._set_value(
            key=f"{self._namespace}:{platform}:{transcription_id}:chat_id",
            value=chat_id,
            ttl_sec=self._ttl_sec,
        )

    async def get_stream_message_id(self, *, platform: str, chat_id: str, transcription_id: str) -> str | None:
        return await self._get_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="stream_message_id",
            )
        )

    async def set_stream_message_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        message_id: str,
    ) -> None:
        await self._set_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="stream_message_id",
            ),
            value=message_id,
            ttl_sec=self._ttl_sec,
        )

    async def get_last_stream_revision(self, *, platform: str, chat_id: str, transcription_id: str) -> int | None:
        raw_value = await self._get_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="last_stream_revision",
            )
        )
        if raw_value is None:
            return None
        try:
            return int(raw_value)
        except ValueError:
            return None

    async def set_last_stream_revision(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        revision: int,
    ) -> None:
        await self._set_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="last_stream_revision",
            ),
            value=str(max(0, revision)),
            ttl_sec=self._ttl_sec,
        )

    async def get_last_stream_hash(self, *, platform: str, chat_id: str, transcription_id: str) -> str | None:
        return await self._get_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="last_stream_hash",
            )
        )

    async def set_last_stream_hash(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        stream_hash: str,
    ) -> None:
        await self._set_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="last_stream_hash",
            ),
            value=stream_hash,
            ttl_sec=self._ttl_sec,
        )

    async def get_stream_segment_count(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
    ) -> int | None:
        raw_value = await self._get_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="stream_segment_count",
            )
        )
        if raw_value is None:
            return None
        try:
            return int(raw_value)
        except ValueError:
            return None

    async def set_stream_segment_count(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        count: int,
    ) -> None:
        await self._set_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="stream_segment_count",
            ),
            value=str(max(0, count)),
            ttl_sec=self._ttl_sec,
        )

    async def get_stream_segment_message_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        segment_index: int,
    ) -> str | None:
        return await self._get_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field=f"stream_segment_message_id:{max(0, segment_index)}",
            )
        )

    async def set_stream_segment_message_id(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        segment_index: int,
        message_id: str,
    ) -> None:
        await self._set_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field=f"stream_segment_message_id:{max(0, segment_index)}",
            ),
            value=message_id,
            ttl_sec=self._ttl_sec,
        )

    async def get_stream_segment_chars(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        segment_index: int,
    ) -> int | None:
        raw_value = await self._get_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field=f"stream_segment_chars:{max(0, segment_index)}",
            )
        )
        if raw_value is None:
            return None
        try:
            return int(raw_value)
        except ValueError:
            return None

    async def set_stream_segment_chars(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        segment_index: int,
        char_count: int,
    ) -> None:
        await self._set_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field=f"stream_segment_chars:{max(0, segment_index)}",
            ),
            value=str(max(0, char_count)),
            ttl_sec=self._ttl_sec,
        )

    async def get_stream_segment_text(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        segment_index: int,
    ) -> str | None:
        return await self._get_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field=f"stream_segment_text:{max(0, segment_index)}",
            )
        )

    async def set_stream_segment_text(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        segment_index: int,
        text: str,
    ) -> None:
        await self._set_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field=f"stream_segment_text:{max(0, segment_index)}",
            ),
            value=text,
            ttl_sec=self._ttl_sec,
        )

    async def is_completion_result_sent(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
    ) -> bool:
        raw_value = await self._get_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="completion_result_sent",
            )
        )
        return raw_value == "1"

    async def mark_completion_result_sent(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
    ) -> None:
        await self._set_value(
            key=self._build_key(
                platform=platform,
                chat_id=chat_id,
                transcription_id=transcription_id,
                field="completion_result_sent",
            ),
            value="1",
            ttl_sec=self._ttl_sec,
        )

    async def claim_completion_result_send(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        ttl_sec: int = 86400,
    ) -> bool:
        key = self._build_key(
            platform=platform,
            chat_id=chat_id,
            transcription_id=transcription_id,
            field="completion_result_sent",
        )
        existing = await self._get_value(key=key)
        if existing is not None:
            return False
        await self._set_value(key=key, value="1", ttl_sec=max(1, ttl_sec))
        return True

    async def mark_processed_update(
        self,
        *,
        platform: str,
        update_key: str,
        ttl_sec: int = 86400,
    ) -> bool:
        key = f"{self._namespace}:{platform}:update:{update_key}"
        existing = await self._get_value(key=key)
        if existing is not None:
            return False
        await self._set_value(key=key, value="1", ttl_sec=max(1, ttl_sec))
        return True

    async def set_pending_confirmation(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
        data: dict,
    ) -> None:
        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:data"
        await self._set_value(key=key, value=json.dumps(data), ttl_sec=600)

    async def get_pending_confirmation(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
    ) -> dict | None:
        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:data"
        value = await self._get_value(key=key)
        if not value:
            return None
        try:
            decoded = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return None
        return decoded if isinstance(decoded, dict) else None

    async def delete_pending_confirmation(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
    ) -> None:
        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:data"
        await self._set_value(key=key, value="", ttl_sec=1)

    async def set_pending_audio_bytes(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
        audio_bytes: bytes,
    ) -> None:
        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:audio"
        encoded_audio = base64.b64encode(audio_bytes).decode("ascii")
        await self._set_value(key=key, value=encoded_audio, ttl_sec=600)

    async def get_pending_audio_bytes(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
    ) -> bytes | None:
        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:audio"
        value = await self._get_value(key=key)
        if not value:
            return None
        try:
            return base64.b64decode(value.encode("ascii"), validate=True)
        except ValueError:
            return value.encode("latin-1")

    async def delete_pending_audio_bytes(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
    ) -> None:
        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:audio"
        await self._set_value(key=key, value="", ttl_sec=1)

    async def set_confirmation_timeout(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
        timeout_sec: int,
    ) -> None:
        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:timeout"
        await self._set_value(key=key, value="1", ttl_sec=max(1, timeout_sec))


class RedisAdapterStateStore(BaseAdapterStateStore):
    def __init__(
        self,
        *,
        redis_client: RedisClient | None = None,
        namespace: str = "adapter_state",
        ttl_sec: int = 86400,
        require_enabled: bool = True,
    ) -> None:
        super().__init__(namespace=namespace, ttl_sec=ttl_sec)
    async def get_nav_message_id(self, *, platform: str, chat_id: str) -> str | None:
        return await self._get_value(
            key=f"{self._namespace}:{platform}:{chat_id}:nav_message_id"
        )

    async def set_nav_message_id(self, *, platform: str, chat_id: str, message_id: str) -> None:
        await self._set_value(
            key=f"{self._namespace}:{platform}:{chat_id}:nav_message_id",
            value=message_id,
            ttl_sec=self._ttl_sec,
        )

    async def get_nav_transcription_id(self, *, platform: str, chat_id: str) -> str | None:
        return await self._get_value(
            key=f"{self._namespace}:{platform}:{chat_id}:nav_transcription_id"
        )

    async def set_nav_transcription_id(self, *, platform: str, chat_id: str, transcription_id: str) -> None:
        await self._set_value(
            key=f"{self._namespace}:{platform}:{chat_id}:nav_transcription_id",
            value=transcription_id,
            ttl_sec=self._ttl_sec,
        )

    async def clear_nav_state(self, *, platform: str, chat_id: str) -> None:
        await self._set_value(key=f"{self._namespace}:{platform}:{chat_id}:nav_message_id", value="", ttl_sec=1)
        await self._set_value(key=f"{self._namespace}:{platform}:{chat_id}:nav_transcription_id", value="", ttl_sec=1)


class RedisAdapterStateStore(BaseAdapterStateStore):
    def __init__(
        self,
        *,
        redis_client: RedisClient | None = None,
        namespace: str = "adapter_state",
        ttl_sec: int = 86400,
        require_enabled: bool = True,
    ) -> None:
        super().__init__(namespace=namespace, ttl_sec=ttl_sec)
        self._redis = redis_client or RedisClient()
        if require_enabled and not self._redis.enabled:
            raise RuntimeError("redis must be enabled for adapter state store")

    async def _get_value(self, *, key: str) -> str | None:
        return await self._redis.get(key=key)

    async def _set_value(self, *, key: str, value: str, ttl_sec: int) -> None:
        persisted = await self._redis.set(key=key, value=value, ex=max(1, ttl_sec))
        if persisted is None:
            raise RuntimeError("failed to persist adapter state in redis")

    async def mark_processed_update(
        self,
        *,
        platform: str,
        update_key: str,
        ttl_sec: int = 86400,
    ) -> bool:
        key = f"{self._namespace}:{platform}:update:{update_key}"
        persisted = await self._redis.set(key=key, value="1", ex=max(1, ttl_sec), nx=True)
        return bool(persisted)

    async def claim_completion_result_send(
        self,
        *,
        platform: str,
        chat_id: str,
        transcription_id: str,
        ttl_sec: int = 86400,
    ) -> bool:
        key = self._build_key(
            platform=platform,
            chat_id=chat_id,
            transcription_id=transcription_id,
            field="completion_result_sent",
        )
        persisted = await self._redis.set(key=key, value="1", ex=max(1, ttl_sec), nx=True)
        return bool(persisted)

    async def find_latest_transcription_id_for_chat(self, *, platform: str, chat_id: str) -> str | None:
        if not self._redis.enabled or getattr(self._redis, "_client", None) is None:
            return None
        redis_client = self._redis._client
        assert redis_client is not None

        prefix = f"{self._namespace}:{platform}:{chat_id}:"
        pattern = f"{prefix}*:status_message_id"

        latest_transcription_id: str | None = None
        latest_edit_ts = -1.0
        async for key in redis_client.scan_iter(match=pattern):
            if not isinstance(key, str):
                continue
            if not key.startswith(prefix):
                continue
            remainder = key[len(prefix) :]
            transcription_id, _, tail = remainder.partition(":")
            if not transcription_id or tail != "status_message_id":
                continue
            edit_ts_raw = await self._redis.get(
                key=f"{self._namespace}:{platform}:{chat_id}:{transcription_id}:last_edit_ts"
            )
            try:
                edit_ts = float(edit_ts_raw or "0")
            except (TypeError, ValueError):
                edit_ts = 0.0
            if edit_ts >= latest_edit_ts:
                latest_edit_ts = edit_ts
                latest_transcription_id = transcription_id

        return latest_transcription_id

    async def find_recent_transcription_ids_for_chat(
        self,
        *,
        platform: str,
        chat_id: str,
        limit: int = 5,
    ) -> list[str]:
        if not self._redis.enabled or getattr(self._redis, "_client", None) is None:
            return []
        redis_client = self._redis._client
        assert redis_client is not None

        safe_limit = max(1, min(limit, 20))
        prefix = f"{self._namespace}:{platform}:{chat_id}:"
        pattern = f"{prefix}*:status_message_id"
        scored: list[tuple[float, str]] = []

        async for key in redis_client.scan_iter(match=pattern):
            if not isinstance(key, str) or not key.startswith(prefix):
                continue
            remainder = key[len(prefix) :]
            transcription_id, _, tail = remainder.partition(":")
            if not transcription_id or tail != "status_message_id":
                continue
            edit_ts_raw = await self._redis.get(
                key=f"{self._namespace}:{platform}:{chat_id}:{transcription_id}:last_edit_ts"
            )
            try:
                edit_ts = float(edit_ts_raw or "0")
            except (TypeError, ValueError):
                edit_ts = 0.0
            scored.append((edit_ts, transcription_id))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [transcription_id for _, transcription_id in scored[:safe_limit]]

    # Confirmation state methods for cost estimation
    async def set_pending_confirmation(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
        data: dict,
    ) -> None:
        """Store pending confirmation data."""
        import json
        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:data"
        await self._redis.set(key=key, value=json.dumps(data), ex=600)  # 10 minutes TTL

    async def get_pending_confirmation(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
    ) -> dict | None:
        """Retrieve pending confirmation data."""
        import json
        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:data"
        value = await self._redis.get(key=key)
        if value is None:
            return None
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return None

    async def delete_pending_confirmation(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
    ) -> None:
        """Delete pending confirmation data."""
        if not self._redis.enabled or getattr(self._redis, "_client", None) is None:
            return
        redis_client = self._redis._client
        assert redis_client is not None

        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:data"
        await redis_client.delete(key)

    async def set_pending_audio_bytes(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
        audio_bytes: bytes,
    ) -> None:
        """Store audio bytes temporarily for pending confirmation."""
        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:audio"
        encoded_audio = base64.b64encode(audio_bytes).decode("ascii")
        await self._redis.set(key=key, value=encoded_audio, ex=600)  # 10 minutes TTL

    async def get_pending_audio_bytes(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
    ) -> bytes | None:
        """Retrieve audio bytes for pending confirmation."""
        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:audio"
        value = await self._redis.get(key=key)
        if value is None:
            return None
        if isinstance(value, bytes):
            return value
        if isinstance(value, str):
            try:
                return base64.b64decode(value.encode("ascii"), validate=True)
            except ValueError:
                return value.encode("latin-1")
        return None

    async def delete_pending_audio_bytes(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
    ) -> None:
        """Delete audio bytes for pending confirmation."""
        if not self._redis.enabled or getattr(self._redis, "_client", None) is None:
            return
        redis_client = self._redis._client
        assert redis_client is not None

        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:audio"
        await redis_client.delete(key)

    async def set_confirmation_timeout(
        self,
        *,
        platform: str,
        chat_id: str,
        confirmation_id: str,
        timeout_sec: int,
    ) -> None:
        """Set timeout for auto-cancel of confirmation."""
        key = f"{self._namespace}:{platform}:{chat_id}:confirmation:{confirmation_id}:timeout"
        await self._redis.set(key=key, value="1", ex=max(1, timeout_sec))
