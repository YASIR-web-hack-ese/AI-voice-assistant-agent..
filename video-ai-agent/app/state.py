"""Layer 5a: Redis short-term conversation buffer, job status, and concurrency locks."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

import redis.asyncio as aioredis

RELEASE_LOCK_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
end
return 0
"""


class StateStore:
    def __init__(
        self,
        redis_url: str,
        *,
        context_ttl_seconds: int = 3600,
        max_turns: int = 10,
        lock_ttl_seconds: int = 30,
        client: aioredis.Redis | None = None,
    ) -> None:
        self._redis = client or aioredis.from_url(redis_url, decode_responses=True)
        self._context_ttl = context_ttl_seconds
        self._max_turns = max_turns
        self._lock_ttl = lock_ttl_seconds

    @staticmethod
    def _context_key(session_id: str) -> str:
        return f"session:{session_id}:context"

    @staticmethod
    def _lock_key(session_id: str) -> str:
        return f"session:{session_id}:lock"

    @staticmethod
    def _job_key(session_id: str) -> str:
        return f"session:{session_id}:job"

    async def ping(self) -> bool:
        try:
            return bool(await self._redis.ping())
        except Exception:
            return False

    async def append_turn(self, session_id: str, role: str, content: str) -> None:
        key = self._context_key(session_id)
        entry = json.dumps(
            {
                "role": role,
                "content": content,
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
        )
        await self._redis.rpush(key, entry)
        await self._redis.ltrim(key, -self._max_turns, -1)
        await self._redis.expire(key, self._context_ttl)

    async def get_context(self, session_id: str) -> list[dict[str, Any]]:
        raw_items = await self._redis.lrange(self._context_key(session_id), 0, -1)
        turns: list[dict[str, Any]] = []
        for raw in raw_items:
            try:
                turns.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
        return turns

    async def acquire_lock(self, session_id: str, ttl: int | None = None) -> str | None:
        token = str(uuid.uuid4())
        acquired = await self._redis.set(
            self._lock_key(session_id),
            token,
            nx=True,
            ex=ttl or self._lock_ttl,
        )
        return token if acquired else None

    async def release_lock(self, session_id: str, token: str) -> None:
        await self._redis.eval(RELEASE_LOCK_LUA, 1, self._lock_key(session_id), token)

    async def set_job_status(self, session_id: str, status_payload: dict[str, Any]) -> None:
        await self._redis.set(
            self._job_key(session_id),
            json.dumps(status_payload),
            ex=self._context_ttl,
        )

    async def get_job_status(self, session_id: str) -> dict[str, Any] | None:
        raw = await self._redis.get(self._job_key(session_id))
        return json.loads(raw) if raw else None

    async def close(self) -> None:
        await self._redis.aclose()
