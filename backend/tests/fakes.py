"""Shared seam fakes (one copy — ticket 16 prefactor).

FakeStorage mirrors the StorageClient protocol in memory: presigned URLs are
synthetic, objects land via ``objects.add`` (use ``put_object`` to also record
a size), no network is touched. FakeProviderClient mirrors the vault's
``get_llm_provider_clients`` seam: outcomes are keyed by the decrypted secret,
so a test can make one key fail and another succeed without any network call.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Literal

from app.core.llm.providers import (
    ProviderFailure,
    ProviderOp,
    ProviderResult,
    ProviderSegment,
)
from app.models.llm_key import LlmCallOutcome


class FakeStorage:
    def __init__(self) -> None:
        self.objects: set[str] = set()
        self.sizes: dict[str, int] = {}
        self.blobs: dict[str, bytes] = {}
        self._counter = 0
        self.last_get: dict | None = None

    def put_object(self, key: str, size: int = 0, data: bytes = b"") -> None:
        self.objects.add(key)
        self.sizes[key] = size
        self.blobs[key] = data

    async def download_to_file(self, key: str, dest: Path) -> None:
        if key not in self.objects:
            raise FileNotFoundError(key)
        dest.write_bytes(self.blobs.get(key, b""))

    async def presign_put(self, key: str, content_type: str, expires_in: int) -> dict:
        self._counter += 1
        return {
            "upload_url": f"https://fake-r2/{key}?sig=put-{self._counter}",
            "object_key": key,
            "expires_in": expires_in,
        }

    async def object_exists(self, key: str) -> bool:
        return key in self.objects

    async def object_size(self, key: str) -> int | None:
        if key not in self.objects:
            return None
        return self.sizes.get(key, 0)

    async def presign_get(
        self,
        key: str,
        expires_in: int,
        filename: str | None = None,
        disposition: str | None = None,
        content_type: str | None = None,
    ) -> dict:
        self.last_get = {
            "filename": filename,
            "disposition": disposition,
            "content_type": content_type,
        }
        disp = disposition or "inline"
        safe = (filename or key.rsplit("/", 1)[-1]).replace('"', "")
        return {
            "playback_url": f"https://fake-r2/{key}?sig=get&disp={disp}&file={safe}",
            "expires_in": expires_in,
        }


class FakeTranscriptionQueue:
    """Queue seam fake: records (lesson_id, job_id), never touches Redis."""

    def __init__(self) -> None:
        self.jobs: list[tuple[str, str]] = []

    async def enqueue(self, lesson_id: str, job_id: str) -> None:
        self.jobs.append((lesson_id, job_id))


class FakeKnowledgeQueue:
    """Knowledge queue seam fake: records mapping/index/generation jobs, never Redis."""

    def __init__(self) -> None:
        self.mapping_jobs: list[tuple[str, str]] = []
        self.indexing_jobs: list[tuple[str, str]] = []
        self.generation_jobs: list[tuple[str, str]] = []

    async def enqueue_mapping(self, lesson_id: str, job_id: str) -> None:
        self.mapping_jobs.append((lesson_id, job_id))

    async def enqueue_indexing(self, lesson_id: str, job_id: str) -> None:
        self.indexing_jobs.append((lesson_id, job_id))

    async def enqueue_generation(self, generation_id: str, job_id: str) -> None:
        self.generation_jobs.append((generation_id, job_id))


class FakeVectorStore:
    """In-memory vector store with real cosine scoring (no Qdrant network)."""

    def __init__(self) -> None:
        # collection name -> point id -> (vector, payload)
        self.collections: dict[str, dict[str, tuple[tuple[float, ...], dict]]] = {}
        self.dimensions: dict[str, int] = {}
        # Ticket 04: payload indexes ensured per collection (names only;
        # the fake filters in Python, but tests assert ensure ran).
        self.payload_indexes: dict[str, set[str]] = {}

    @staticmethod
    def _name(course_id) -> str:  # type: ignore[no-untyped-def]
        from app.core.vector_store import collection_name

        return collection_name(course_id)

    async def ensure_collection(self, course_id, dimensions: int) -> None:  # type: ignore[no-untyped-def]
        name = self._name(course_id)
        self.collections.setdefault(name, {})
        self.dimensions[name] = dimensions
        await self.ensure_indexes(course_id)

    async def ensure_indexes(self, course_id) -> None:  # type: ignore[no-untyped-def]
        self.payload_indexes.setdefault(
            self._name(course_id), {"lesson_id", "source_type", "chunk_index"}
        )

    async def upsert(self, course_id, points: list) -> None:  # type: ignore[no-untyped-def]
        name = self._name(course_id)
        bucket = self.collections.setdefault(name, {})
        for point in points:
            bucket[point.id] = (tuple(point.vector), dict(point.payload))

    async def delete_lesson(self, course_id, lesson_id) -> None:  # type: ignore[no-untyped-def]
        bucket = self.collections.get(self._name(course_id), {})
        doomed = [
            pid
            for pid, (_vec, payload) in bucket.items()
            if payload.get("lesson_id") == str(lesson_id)
        ]
        for pid in doomed:
            del bucket[pid]

    async def search(
        self, course_id, vector: tuple[float, ...], *, limit: int, score_threshold=None  # type: ignore[no-untyped-def]
    ) -> list:
        from app.core.vector_store import VectorHit

        bucket = self.collections.get(self._name(course_id), {})
        hits = [
            VectorHit(
                id=pid,
                score=_cosine(tuple(vector), vec),
                payload=dict(payload),
            )
            for pid, (vec, payload) in bucket.items()
        ]
        if score_threshold is not None:
            hits = [h for h in hits if h.score >= score_threshold]
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:limit]

    async def fetch_by_chunk_range(self, course_id, lesson_id, source_type, lo, hi):  # type: ignore[no-untyped-def]
        """Ticket 04 neighbour fetch with the real store's semantics:
        same lesson+source, chunk_index in [lo, hi], story order."""
        from app.core.vector_store import VectorHit

        await self.ensure_indexes(course_id)
        bucket = self.collections.get(self._name(course_id), {})
        hits = [
            VectorHit(id=pid, score=0.0, payload=dict(payload))
            for pid, (_vec, payload) in bucket.items()
            if payload.get("lesson_id") == str(lesson_id)
            and payload.get("source_type") == source_type
            and isinstance(payload.get("chunk_index"), int)
            and lo <= payload["chunk_index"] <= hi
        ]
        hits.sort(key=lambda hit: hit.payload["chunk_index"])
        return hits

    async def close(self) -> None:
        return None


def _cosine(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    import math

    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class FakeCaptionsCache:
    """In-memory caption cache with the same versioned-key contract."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def set(self, key: str, value: str, ttl: int) -> None:
        self.data[key] = value

    async def delete(self, key: str) -> None:
        self.data.pop(key, None)


class FakeChatCache:
    """In-memory answer cache (ticket 04) with the Redis seam contract.

    ``fail=True`` makes every operation raise, proving cache errors
    degrade to misses instead of failing asks.
    """

    def __init__(self, *, fail: bool = False) -> None:
        self.data: dict[str, str] = {}
        self.fail = fail

    async def get(self, key: str) -> str | None:
        if self.fail:
            raise RuntimeError("chat cache down")
        return self.data.get(key)

    async def set(self, key: str, value: str, ttl: int) -> None:
        if self.fail:
            raise RuntimeError("chat cache down")
        self.data[key] = value


class FailingChatCache(FakeChatCache):
    def __init__(self) -> None:
        super().__init__(fail=True)


class FakeProviderClient:
    """Provider seam fake: no network, deterministic per-key outcomes."""

    op_kind: Literal["chat", "embed"] = "chat"

    def __init__(
        self,
        outcomes: dict[str, LlmCallOutcome] | None = None,
        default: LlmCallOutcome = LlmCallOutcome.success,
        handler: Callable[[ProviderOp, str], ProviderResult] | None = None,
    ) -> None:
        self.outcomes = outcomes or {}
        self.default = default
        self.handler = handler
        self.seen: list[tuple[str, str]] = []  # (model, plaintext key)
        self.ops: list[ProviderOp] = []

    async def call(self, op: ProviderOp, api_key: str) -> ProviderResult:
        model = op.model
        self.ops.append(op)
        self.seen.append((model, api_key))
        outcome = self.outcomes.get(api_key, self.default)
        if outcome != LlmCallOutcome.success:
            raise ProviderFailure(outcome, f"provider rejected key ending {api_key[-4:]}")
        if self.handler is not None:
            return self.handler(op, api_key)
        if op.kind == "embed":
            return ProviderResult(
                embedding=tuple([0.1] * (op.dimensions or 4)),
            )
        if op.schema is not None:
            # No handler: structured output stays absent so callers exercise
            # their output-validation path (never a fake-valid instance).
            return ProviderResult(text=op.text)
        if op.kind == "transcribe":
            return ProviderResult(
                text="نص",
                segments=(ProviderSegment(0.0, 1.0, "نص"),),
                duration=1.0,
            )
        return ProviderResult(tokens_in=4, tokens_out=2, text=op.text)
