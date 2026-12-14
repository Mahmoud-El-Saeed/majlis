import uuid
from datetime import UTC, date, datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge import (
    ChatDailyUsage,
    ChatMessage,
    ChatMessageRole,
    ChatSession,
)


class ChatRepository:
    """Ticket 04 daily quota counter, atomic like the vault's.

    One conditional upsert claims a question (the row lock serializes
    competing callers; ``WHERE attempted < limit`` makes the loser get
    no row instead of an overshoot). The row lives in Postgres — the
    authoritative store — so a Redis flush can never reset a quota.
    """

    async def reserve(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        course_id: uuid.UUID,
        day: date,
        limit: int,
    ) -> bool:
        stmt = pg_insert(ChatDailyUsage).values(
            user_id=user_id, course_id=course_id, day=day, attempted=1
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[
                ChatDailyUsage.user_id,
                ChatDailyUsage.course_id,
                ChatDailyUsage.day,
            ],
            set_={"attempted": ChatDailyUsage.attempted + 1},
            where=ChatDailyUsage.attempted < limit,
        )
        result = await db.execute(
            stmt.returning(ChatDailyUsage.attempted)
        )
        return result.scalar_one_or_none() is not None

    async def refund(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        course_id: uuid.UUID,
        day: date,
    ) -> None:
        """Return one reserved question (provider-busy turns only).

        Commits itself: the caller is about to raise, and the request
        session would roll an uncommitted refund back.
        """
        await db.execute(
            update(ChatDailyUsage)
            .where(
                ChatDailyUsage.user_id == user_id,
                ChatDailyUsage.course_id == course_id,
                ChatDailyUsage.day == day,
            )
            .values(attempted=func.greatest(ChatDailyUsage.attempted - 1, 0))
        )
        await db.commit()

    async def used_today(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        course_id: uuid.UUID,
        day: date,
    ) -> int:
        result = await db.execute(
            select(ChatDailyUsage.attempted).where(
                ChatDailyUsage.user_id == user_id,
                ChatDailyUsage.course_id == course_id,
                ChatDailyUsage.day == day,
            )
        )
        value = result.scalar_one_or_none()
        return int(value) if value is not None else 0

    # --- Persistent conversation history (ticket 04, Slice 4C) ----------

    async def get_owned_session(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID,
        user_id: uuid.UUID,
        course_id: uuid.UUID,
    ) -> ChatSession | None:
        """The actor's own session in this course, or None.

        Ownership is per-user regardless of role, and the course filter
        makes a session id from another course read as missing — the
        caller answers 404 either way (no existence probing).
        """
        result = await db.execute(
            select(ChatSession).where(
                ChatSession.id == session_id,
                ChatSession.user_id == user_id,
                ChatSession.course_id == course_id,
            )
        )
        return result.scalars().first()

    async def list_sessions(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        course_id: uuid.UUID,
        limit: int,
    ) -> list[ChatSession]:
        result = await db.execute(
            select(ChatSession)
            .where(
                ChatSession.user_id == user_id,
                ChatSession.course_id == course_id,
            )
            .order_by(ChatSession.updated_at.desc(), ChatSession.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def list_messages(
        self, db: AsyncSession, *, session_id: uuid.UUID
    ) -> list[ChatMessage]:
        result = await db.execute(
            select(ChatMessage)
            .where(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.position.asc())
        )
        return list(result.scalars().all())

    async def append_turn(
        self,
        db: AsyncSession,
        *,
        session: ChatSession | None,
        user_id: uuid.UUID,
        course_id: uuid.UUID,
        title: str,
        question: str,
        answer_text: str,
        refused: bool,
        citations: list,
        pipeline_version: str,
    ) -> ChatSession:
        """Persist one completed user+assistant pair atomically.

        Creates the session when ``session`` is None (create-on-first-ask,
        so no empty sessions exist). Appending to an existing session
        locks its row first, serializing position assignment per session.
        The caller owns the transaction commit (the request session
        commits on success); nothing here commits itself.
        """
        if session is None:
            session = ChatSession(user_id=user_id, course_id=course_id, title=title)
            db.add(session)
            await db.flush()
        else:
            locked = (
                await db.execute(
                    select(ChatSession)
                    .where(ChatSession.id == session.id)
                    .with_for_update()
                )
            ).scalars().first()
            if locked is not None:
                session = locked

        last_position = (
            await db.execute(
                select(func.max(ChatMessage.position)).where(
                    ChatMessage.session_id == session.id
                )
            )
        ).scalar_one_or_none()
        next_position = (int(last_position) + 1) if last_position is not None else 0

        db.add(
            ChatMessage(
                session_id=session.id,
                position=next_position,
                role=ChatMessageRole.user,
                text=question,
                refused=False,
                citations=[],
                pipeline_version=pipeline_version,
            )
        )
        db.add(
            ChatMessage(
                session_id=session.id,
                position=next_position + 1,
                role=ChatMessageRole.assistant,
                text=answer_text,
                refused=refused,
                citations=citations,
                pipeline_version=pipeline_version,
            )
        )
        session.updated_at = datetime.now(UTC)
        await db.flush()
        return session

    async def delete_session(self, db: AsyncSession, session: ChatSession) -> None:
        await db.delete(session)
        await db.flush()


chat_repository = ChatRepository()
