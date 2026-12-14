"""Vector-store seam for the Knowledge core (ticket 03, ADR-0017).

One Qdrant collection per course. Production talks to Qdrant Cloud; local
development to the compose service. Tests substitute `FakeVectorStore`
(`tests/fakes.py`) at this protocol — no Qdrant network in unit tests.
"""

import uuid
from dataclasses import dataclass
from typing import Protocol

from qdrant_client import AsyncQdrantClient, models


@dataclass(frozen=True)
class VectorPoint:
    id: str
    vector: tuple[float, ...]
    payload: dict


@dataclass(frozen=True)
class VectorHit:
    id: str
    score: float
    payload: dict


def collection_name(course_id: uuid.UUID) -> str:
    return f"course_{course_id.hex}"


# Story-order sentinel: points predating chunk_index (ticket 04) sort
# after every indexed chunk within their (lesson, source) group.
UNINDEXED_CHUNK_LAST = 1 << 62


class VectorStore(Protocol):
    async def ensure_collection(self, course_id: uuid.UUID, dimensions: int) -> None: ...

    async def ensure_indexes(self, course_id: uuid.UUID) -> None: ...

    async def upsert(self, course_id: uuid.UUID, points: list[VectorPoint]) -> None: ...

    async def delete_lesson(self, course_id: uuid.UUID, lesson_id: uuid.UUID) -> None: ...

    async def search(
        self,
        course_id: uuid.UUID,
        vector: tuple[float, ...],
        *,
        limit: int,
        score_threshold: float | None = None,
    ) -> list[VectorHit]: ...

    async def fetch_by_chunk_range(
        self,
        course_id: uuid.UUID,
        lesson_id: uuid.UUID,
        source_type: str,
        lo: int,
        hi: int,
    ) -> list[VectorHit]: ...

    async def close(self) -> None: ...


class QdrantVectorStore:
    # Ticket 04: payload indexes for the neighbour-fetch filter. Created
    # at collection-ingestion time (see ensure_indexes), never per ask.
    _PAYLOAD_INDEXES = {
        "lesson_id": models.PayloadSchemaType.KEYWORD,
        "source_type": models.PayloadSchemaType.KEYWORD,
        "chunk_index": models.PayloadSchemaType.INTEGER,
    }

    def __init__(self, url: str, api_key: str = "") -> None:
        self._client = AsyncQdrantClient(url=url, api_key=api_key or None)
        self._ensured_indexes: set[str] = set()

    async def ensure_collection(self, course_id: uuid.UUID, dimensions: int) -> None:
        name = collection_name(course_id)
        if not await self._client.collection_exists(name):
            await self._client.create_collection(
                collection_name=name,
                vectors_config=models.VectorParams(
                    size=dimensions, distance=models.Distance.COSINE
                ),
            )
        # Both branches: collections created before ticket 04 exist
        # already and would otherwise never gain the new indexes.
        await self.ensure_indexes(course_id)

    async def ensure_indexes(self, course_id: uuid.UUID) -> None:
        """Idempotently create missing payload indexes for one collection.

        Runs at ingestion time via ensure_collection; the in-process set
        means the fetch path pays at most one schema inspection per
        collection per process, never one per question.
        """
        name = collection_name(course_id)
        if name in self._ensured_indexes:
            return
        if not await self._client.collection_exists(name):
            return
        info = await self._client.get_collection(name)
        existing = set((info.payload_schema or {}).keys())
        for field, schema in self._PAYLOAD_INDEXES.items():
            if field not in existing:
                await self._client.create_payload_index(
                    collection_name=name,
                    field_name=field,
                    field_schema=schema,
                )
        self._ensured_indexes.add(name)

    async def upsert(self, course_id: uuid.UUID, points: list[VectorPoint]) -> None:
        if not points:
            return
        await self._client.upsert(
            collection_name=collection_name(course_id),
            points=[
                models.PointStruct(
                    id=point.id, vector=list(point.vector), payload=point.payload
                )
                for point in points
            ],
        )

    async def delete_lesson(
        self, course_id: uuid.UUID, lesson_id: uuid.UUID
    ) -> None:
        name = collection_name(course_id)
        if not await self._client.collection_exists(name):
            return
        await self._client.delete(
            collection_name=name,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="lesson_id",
                            match=models.MatchValue(value=str(lesson_id)),
                        )
                    ]
                )
            ),
        )

    async def search(
        self,
        course_id: uuid.UUID,
        vector: tuple[float, ...],
        *,
        limit: int,
        score_threshold: float | None = None,
    ) -> list[VectorHit]:
        name = collection_name(course_id)
        if not await self._client.collection_exists(name):
            return []
        result = await self._client.query_points(
            collection_name=name,
            query=list(vector),
            limit=limit,
            score_threshold=score_threshold,
            with_payload=True,
        )
        return [
            VectorHit(
                id=str(point.id),
                score=float(point.score),
                payload=dict(point.payload or {}),
            )
            for point in result.points
        ]

    async def fetch_by_chunk_range(
        self,
        course_id: uuid.UUID,
        lesson_id: uuid.UUID,
        source_type: str,
        lo: int,
        hi: int,
    ) -> list[VectorHit]:
        """Ticket 04 neighbour fetch: points of one lesson+source whose
        chunk_index lies in [lo, hi], payload only, story order.

        Sorting happens client-side (few points: at most 2*radius+1 per
        anchor) rather than relying on server-side order_by semantics.
        """
        name = collection_name(course_id)
        if not await self._client.collection_exists(name):
            return []
        await self.ensure_indexes(course_id)
        scroll_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="lesson_id",
                    match=models.MatchValue(value=str(lesson_id)),
                ),
                models.FieldCondition(
                    key="source_type",
                    match=models.MatchValue(value=source_type),
                ),
                models.FieldCondition(
                    key="chunk_index",
                    range=models.Range(gte=lo, lte=hi),
                ),
            ]
        )
        hits: list[VectorHit] = []
        offset = None
        while True:
            points, offset = await self._client.scroll(
                collection_name=name,
                scroll_filter=scroll_filter,
                limit=64,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            hits.extend(
                VectorHit(
                    id=str(point.id),
                    score=0.0,
                    payload=dict(point.payload or {}),
                )
                for point in points
            )
            if offset is None:
                break
        def story_key(hit: VectorHit) -> int:
            value = hit.payload.get("chunk_index")
            return value if isinstance(value, int) else UNINDEXED_CHUNK_LAST

        hits.sort(key=story_key)
        return hits

    async def close(self) -> None:
        await self._client.close()


def build_vector_store(url: str, api_key: str = "") -> QdrantVectorStore:
    return QdrantVectorStore(url, api_key)
