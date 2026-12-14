from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response

from app.api.dependencies import (
    AdminDep,
    ChatCacheDep,
    ConfirmRateLimitDep,
    CurrentUserDep,
    DbDep,
    KnowledgeQueueDep,
    LlmClientsDep,
    VectorStoreDep,
)
from app.core.llm.providers import ProviderFailure
from app.models.knowledge import EvalVerdict, RagGateStatus
from app.schemas.common import enum_str
from app.schemas.knowledge import (
    BookPassagesOut,
    ChatMessageOut,
    ChatSessionDetailOut,
    ChatSessionOut,
    EvalGradesIn,
    ExplanationLinksIn,
    KnowledgeAnswerOut,
    KnowledgeAskIn,
    KnowledgeChatStatusOut,
    KnowledgeStatusOut,
    RagEvalResultOut,
    RagEvalRunOut,
    RagLatestEvalOut,
    ReindexOut,
    to_knowledge_status,
)
from app.services import book_mapping
from app.services import chat as chat_service
from app.services import knowledge as knowledge_service
from app.services.book_mapping import (
    BookMappingConflict,
    BookMappingError,
    BookMappingNotFound,
)
from app.services.chat import ChatBurstLimited, ChatQuotaExceeded
from app.services.course_service import CourseForbidden, CourseNotFound
from app.services.knowledge import (
    KnowledgeError,
    KnowledgeForbidden,
    KnowledgeGateClosed,
    KnowledgeNotFound,
)
from app.services.llm_key_service import LlmCallFailed, LlmKeyError, LlmUnavailable
from app.services.storage import StorageConflict, StorageError, StorageForbidden, StorageNotFound

router = APIRouter(tags=["knowledge"])


def _error_status(e: Exception, *, busy: bool = False) -> int:
    if isinstance(
        e,
        (BookMappingNotFound, KnowledgeNotFound, StorageNotFound, CourseNotFound),
    ):
        return 404
    if isinstance(e, (StorageForbidden, CourseForbidden, KnowledgeForbidden)):
        return 403
    if isinstance(
        e, (BookMappingConflict, KnowledgeGateClosed, StorageConflict)
    ):
        return 409
    if busy:
        return 503
    return 400


def _run_out(run, results):  # type: ignore[no-untyped-def]
    if run is None:
        return None
    return RagEvalRunOut(
        id=str(run.id),
        course_id=str(run.course_id),
        created_at=run.created_at,
        pipeline_version=run.pipeline_version,
        results=[
            RagEvalResultOut(
                id=str(r.id),
                question=r.question,
                answer=r.answer,
                refused=r.refused,
                citations=r.citations or [],
                verdict=str(r.verdict),
                note=r.note,
            )
            for r in results
        ],
    )


@router.post("/lessons/{lesson_id}/book-passages/generate", response_model=KnowledgeStatusOut)
async def generate_book_passages(
    db: DbDep,
    user: CurrentUserDep,
    queue: KnowledgeQueueDep,
    _limit: ConfirmRateLimitDep,
    lesson_id: str,
) -> KnowledgeStatusOut:
    try:
        lesson = await book_mapping.start_mapping(db, user, lesson_id, queue)
    except (BookMappingError, StorageError, CourseNotFound, CourseForbidden) as e:
        raise HTTPException(
            status_code=_error_status(e), detail=e.message  # type: ignore[attr-defined]
        ) from None
    return to_knowledge_status(lesson)


@router.get("/lessons/{lesson_id}/book-passages", response_model=BookPassagesOut)
async def get_book_passages(
    db: DbDep, user: CurrentUserDep, lesson_id: str
) -> BookPassagesOut:
    try:
        return await book_mapping.get_passages(db, user, lesson_id)
    except (BookMappingError, StorageError, CourseNotFound, CourseForbidden) as e:
        raise HTTPException(
            status_code=_error_status(e), detail=e.message  # type: ignore[attr-defined]
        ) from None


@router.put("/lessons/{lesson_id}/explanation-links", response_model=BookPassagesOut)
async def replace_explanation_links(
    db: DbDep,
    user: CurrentUserDep,
    queue: KnowledgeQueueDep,
    lesson_id: str,
    data: ExplanationLinksIn,
) -> BookPassagesOut:
    try:
        return await book_mapping.replace_explanation_links(
            db, user, lesson_id, data.links, queue
        )
    except (BookMappingError, StorageError, CourseNotFound, CourseForbidden) as e:
        raise HTTPException(
            status_code=_error_status(e), detail=e.message  # type: ignore[attr-defined]
        ) from None


@router.post("/courses/{course_id}/knowledge/reindex", response_model=ReindexOut)
async def reindex_course(
    db: DbDep,
    user: CurrentUserDep,
    queue: KnowledgeQueueDep,
    _limit: ConfirmRateLimitDep,
    course_id: str,
) -> ReindexOut:
    try:
        queued = await knowledge_service.start_course_reindex(db, user, course_id, queue)
    except (KnowledgeError, CourseNotFound) as e:
        raise HTTPException(
            status_code=_error_status(e), detail=e.message  # type: ignore[attr-defined]
        ) from None
    return ReindexOut(queued=queued)


@router.post("/courses/{course_id}/knowledge/ask", response_model=KnowledgeAnswerOut)
async def ask_course(
    db: DbDep,
    user: CurrentUserDep,
    clients: LlmClientsDep,
    vectors: VectorStoreDep,
    cache: ChatCacheDep,
    course_id: str,
    data: KnowledgeAskIn,
) -> KnowledgeAnswerOut:
    try:
        result = await chat_service.ask_chat(
            db,
            user,
            course_id,
            data.question,
            clients=clients,
            vectors=vectors,
            cache=cache,
            session_id=data.session_id,
        )
    except KnowledgeGateClosed as e:
        raise HTTPException(status_code=409, detail=e.message) from None
    except (ChatQuotaExceeded, ChatBurstLimited) as e:
        raise HTTPException(status_code=429, detail=e.message) from None
    except (KnowledgeError, CourseNotFound, CourseForbidden) as e:
        raise HTTPException(
            status_code=_error_status(e, busy=True), detail=e.message  # type: ignore[attr-defined]
        ) from None
    except (LlmUnavailable, LlmCallFailed, LlmKeyError) as e:
        raise HTTPException(status_code=503, detail=e.message) from None
    except ProviderFailure:
        raise HTTPException(status_code=503, detail="The AI provider call failed.") from None
    return KnowledgeAnswerOut(
        refused=result.refused,
        answer=result.answer,
        citations=result.citations,
        session_id=result.session_id,
    )


@router.get(
    "/courses/{course_id}/knowledge/chat-status",
    response_model=KnowledgeChatStatusOut,
)
async def get_chat_status(
    db: DbDep, user: CurrentUserDep, course_id: str
) -> KnowledgeChatStatusOut:
    try:
        status = await chat_service.chat_status(db, user, course_id)
    except (KnowledgeError, CourseNotFound, CourseForbidden) as e:
        raise HTTPException(
            status_code=_error_status(e), detail=e.message  # type: ignore[attr-defined]
        ) from None
    return KnowledgeChatStatusOut(
        chat_enabled=status.chat_enabled,
        quota_applies=status.quota_applies,
        daily_limit=status.daily_limit,
        used_today=status.used_today,
        remaining_today=status.remaining_today,
    )


@router.get(
    "/courses/{course_id}/knowledge/chat-sessions",
    response_model=list[ChatSessionOut],
)
async def list_chat_sessions(
    db: DbDep,
    user: CurrentUserDep,
    course_id: str,
    # Page size; the service clamps it to CHAT_SESSIONS_LIST_MAX (config).
    limit: Annotated[int, Query(ge=1)] = 50,
) -> list[ChatSessionOut]:
    try:
        sessions = await chat_service.list_chat_sessions(
            db, user, course_id, limit=limit
        )
    except (KnowledgeError, CourseNotFound, CourseForbidden) as e:
        raise HTTPException(
            status_code=_error_status(e), detail=e.message  # type: ignore[attr-defined]
        ) from None
    return [
        ChatSessionOut(
            id=str(s.id),
            title=s.title,
            created_at=s.created_at,
            updated_at=s.updated_at,
        )
        for s in sessions
    ]


@router.get(
    "/courses/{course_id}/knowledge/chat-sessions/{session_id}",
    response_model=ChatSessionDetailOut,
)
async def get_chat_session(
    db: DbDep,
    user: CurrentUserDep,
    course_id: str,
    session_id: str,
) -> ChatSessionDetailOut:
    try:
        session, messages = await chat_service.get_chat_session(
            db, user, course_id, session_id
        )
    except (KnowledgeError, CourseNotFound, CourseForbidden) as e:
        raise HTTPException(
            status_code=_error_status(e), detail=e.message  # type: ignore[attr-defined]
        ) from None
    return ChatSessionDetailOut(
        id=str(session.id),
        title=session.title,
        created_at=session.created_at,
        updated_at=session.updated_at,
        messages=[
            ChatMessageOut(
                position=m.position,
                role=enum_str(m.role),
                text=m.text,
                refused=m.refused,
                citations=m.citations or [],
            )
            for m in messages
        ],
    )


@router.delete(
    "/courses/{course_id}/knowledge/chat-sessions/{session_id}",
    status_code=204,
)
async def delete_chat_session(
    db: DbDep,
    user: CurrentUserDep,
    course_id: str,
    session_id: str,
) -> Response:
    try:
        await chat_service.delete_chat_session(db, user, course_id, session_id)
    except (KnowledgeError, CourseNotFound, CourseForbidden) as e:
        raise HTTPException(
            status_code=_error_status(e), detail=e.message  # type: ignore[attr-defined]
        ) from None
    return Response(status_code=204)


def _latest_eval_out(run, results, gate) -> RagLatestEvalOut:  # type: ignore[no-untyped-def]
    """Ticket 04: the panel must claim the *effective* verdict — a pass
    stamped with another pipeline version is stale, not passed."""
    status = gate.status if gate is not None else RagGateStatus.pending
    stored = gate.pipeline_version if gate is not None else None
    return RagLatestEvalOut(
        gate_status=str(status),
        run=_run_out(run, results),
        stored_pipeline_version=stored,
        serving_pipeline_version=knowledge_service.serving_pipeline_version(),
        effective_status=knowledge_service.effective_gate_status(status, stored),
    )


@router.get("/courses/{course_id}/knowledge/eval/latest", response_model=RagLatestEvalOut)
async def latest_eval(
    db: DbDep, user: AdminDep, course_id: str
) -> RagLatestEvalOut:
    try:
        run, results, gate = await knowledge_service.latest_eval_run(db, course_id)
    except (KnowledgeError, CourseNotFound) as e:
        raise HTTPException(
            status_code=_error_status(e), detail=e.message  # type: ignore[attr-defined]
        ) from None
    return _latest_eval_out(run, results, gate)


@router.put(
    "/courses/{course_id}/knowledge/eval/{run_id}/grades",
    response_model=RagLatestEvalOut,
)
async def submit_grades(
    db: DbDep,
    user: AdminDep,
    course_id: str,
    run_id: str,
    data: EvalGradesIn,
) -> RagLatestEvalOut:
    grades = [
        (g.result_id,
         EvalVerdict.passed if g.verdict == "passed" else EvalVerdict.failed,
         g.note)
        for g in data.grades
    ]
    try:
        await knowledge_service.submit_eval_grades(
            db, actor=user, course_id=course_id, run_id=run_id, grades=grades
        )
        run, results, gate = await knowledge_service.latest_eval_run(db, course_id)
    except (KnowledgeError, CourseNotFound) as e:
        raise HTTPException(
            status_code=_error_status(e), detail=e.message  # type: ignore[attr-defined]
        ) from None
    return _latest_eval_out(run, results, gate)
