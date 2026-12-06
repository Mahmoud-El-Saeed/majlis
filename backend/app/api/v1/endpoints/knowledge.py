from fastapi import APIRouter, HTTPException

from app.api.dependencies import (
    AdminDep,
    ConfirmRateLimitDep,
    CurrentUserDep,
    DbDep,
    KnowledgeQueueDep,
    LlmClientsDep,
    VectorStoreDep,
)
from app.core.llm.providers import ProviderFailure
from app.models.knowledge import EvalVerdict
from app.schemas.knowledge import (
    BookPassagesOut,
    EvalGradesIn,
    ExplanationLinksIn,
    KnowledgeAnswerOut,
    KnowledgeAskIn,
    KnowledgeStatusOut,
    RagEvalResultOut,
    RagEvalRunOut,
    RagLatestEvalOut,
    ReindexOut,
    to_knowledge_status,
)
from app.services import book_mapping
from app.services import knowledge as knowledge_service
from app.services.book_mapping import (
    BookMappingConflict,
    BookMappingError,
    BookMappingNotFound,
)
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
    course_id: str,
    data: KnowledgeAskIn,
) -> KnowledgeAnswerOut:
    try:
        result = await knowledge_service.ask_endpoint(
            db, user, course_id, data.question, clients, vectors
        )
    except KnowledgeGateClosed as e:
        raise HTTPException(status_code=409, detail=e.message) from None
    except (KnowledgeError, CourseNotFound, CourseForbidden) as e:
        raise HTTPException(
            status_code=_error_status(e, busy=True), detail=e.message  # type: ignore[attr-defined]
        ) from None
    except (LlmUnavailable, LlmCallFailed, LlmKeyError) as e:
        raise HTTPException(status_code=503, detail=e.message) from None
    except ProviderFailure:
        raise HTTPException(status_code=503, detail="The AI provider call failed.") from None
    return KnowledgeAnswerOut(
        refused=result.refused, answer=result.answer, citations=result.citations
    )


@router.get("/courses/{course_id}/knowledge/eval/latest", response_model=RagLatestEvalOut)
async def latest_eval(
    db: DbDep, user: AdminDep, course_id: str
) -> RagLatestEvalOut:
    try:
        run, results, gate_status = await knowledge_service.latest_eval_run(db, course_id)
    except (KnowledgeError, CourseNotFound) as e:
        raise HTTPException(
            status_code=_error_status(e), detail=e.message  # type: ignore[attr-defined]
        ) from None
    return RagLatestEvalOut(gate_status=str(gate_status), run=_run_out(run, results))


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
        run, results, gate_status = await knowledge_service.latest_eval_run(db, course_id)
    except (KnowledgeError, CourseNotFound) as e:
        raise HTTPException(
            status_code=_error_status(e), detail=e.message  # type: ignore[attr-defined]
        ) from None
    return RagLatestEvalOut(gate_status=str(gate_status), run=_run_out(run, results))
