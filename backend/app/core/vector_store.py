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


class VectorStore(Protocol):
    async def ensure_collection(self, course_id: uuid.UUID, dimensions: int) -> None: ...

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

    async def close(self) -> None: ...


class QdrantVectorStore:
    def __init__(self, url: str, api_key: str = "") -> None:
        self._client = AsyncQdrantClient(url=url, api_key=api_key or None)

    async def ensure_collection(self, course_id: uuid.UUID, dimensions: int) -> None:
        name = collection_name(course_id)
        if await self._client.collection_exists(name):
            return
        await self._client.create_collection(
            collection_name=name,
            vectors_config=models.VectorParams(
                size=dimensions, distance=models.Distance.COSINE
            ),
        )
        await self._client.create_payload_index(
            collection_name=name,
            field_name="lesson_id",
            field_schema=models.PayloadSchemaType.KEYWORD,
        )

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

    async def close(self) -> None:
        await self._client.close()


def build_vector_store(url: str, api_key: str = "") -> QdrantVectorStore:
    return QdrantVectorStore(url, api_key)
