"""Answer-cache seam (ticket 04).

Postgres quota is authoritative; this cache is best-effort only. The
key carries the course knowledge epoch and the derived pipeline
version, so any content or pipeline change makes old answers
unreachable by construction — no delete sweeps — and the TTL is just
the fallback. Every cache error degrades to a miss in the caller.
"""

import hashlib
import uuid
from typing import Protocol

from redis import asyncio as aioredis

from app.core.rate_limit import get_redis


class ChatCache(Protocol):
    async def get(self, key: str) -> str | None: ...

    async def set(self, key: str, value: str, ttl: int) -> None: ...


class RedisChatCache:
    def __init__(self, redis: aioredis.Redis | None = None) -> None:
        self._redis = redis

    @property
    def redis(self) -> aioredis.Redis:
        return self._redis or get_redis()

    async def get(self, key: str) -> str | None:
        value = await self.redis.get(key)
        return value if isinstance(value, str) else None

    async def set(self, key: str, value: str, ttl: int) -> None:
        await self.redis.set(key, value, ex=ttl)


def chat_cache_key(
    course_id: uuid.UUID,
    knowledge_version: int,
    pipeline_version: str,
    normalized_question: str,
    history_digest: str | None = None,
) -> str:
    digest = hashlib.sha256(normalized_question.encode("utf-8")).hexdigest()
    key = f"mj:chat:v2:{course_id}:{knowledge_version}:{pipeline_version}:{digest}"
    # Ticket 04 Slice 4C: with conversation context the same words are a
    # different question — a follow-up must never hit the standalone entry.
    if history_digest:
        key = f"{key}:{history_digest}"
    return key
