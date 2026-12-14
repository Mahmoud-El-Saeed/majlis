"""Ticket 03: grounded answering + the manual quality gate.

Fakes sit at the Knowledge core seam: a keyword embedding fake (in-scope vs
out-of-scope vectors are orthogonal) and a structured generation fake.
The gate blocks the HTTP ask path until the admin records a pass; the
service-level eval path bypasses it by design.
"""

import uuid

from sqlalchemy import select

from app.api import dependencies as deps
from app.core.llm.providers import ProviderOp, ProviderResult
from app.models.knowledge import RagEvalResult
from app.models.lesson import Lesson
from app.models.llm_key import LlmProvider
from app.models.user import Role, User
from app.schemas.knowledge import CitationOut
from app.services.knowledge import (
    AnswerResult,
    _AnswerOut,
    answer_course_question,
    record_eval_run,
    run_eval_questions,
)
from tests.fakes import FakeProviderClient
from tests.helpers import create_llm_key, create_user_in_db, login, open_db_session
from tests.test_book_passages import (
    _book_course,
    _lesson_with_captions,
    _mapping_provider,
    _run_mapping,
)


def _embedder() -> FakeProviderClient:
    def handler(op: ProviderOp, _key: str) -> ProviderResult:
        dim = op.dimensions or 768
        vector = [0.0] * dim
        vector[1] = 1.0 if "خارجي" in op.text else 0.0
        vector[0] = 0.0 if "خارجي" in op.text else 1.0
        if "خارجي" not in op.text:
            vector[0] = 1.0
        return ProviderResult(embedding=tuple(vector))

    return FakeProviderClient(handler=handler)


def _generator() -> FakeProviderClient:
    def handler(op: ProviderOp, _key: str) -> ProviderResult:
        assert op.schema is _AnswerOut
        if "سؤال خارجي" in op.text:
            return ProviderResult(
                structured=_AnswerOut(refused=True, answer="", source_refs=[])
            )
        if "إجابة فارغة" in op.text:
            return ProviderResult(
                structured=_AnswerOut(refused=False, answer="  ", source_refs=["S1"])
            )
        return ProviderResult(
            structured=_AnswerOut(
                refused=False,
                answer="التوحيد هو إفراد الله بالعبادة.",
                source_refs=["S1", "S99"],
            )
        )

    return FakeProviderClient(handler=handler)


async def _indexed_course(client):
    headers, course_id = await _book_course(
        client, email="sheikh-answer@example.com"
    )
    lesson_id = await _lesson_with_captions(client, headers, course_id)
    await _run_mapping(lesson_id, {"groq": _mapping_provider()})
    body = (
        await client.get(
            f"/api/v1/lessons/{lesson_id}/book-passages", headers=headers
        )
    ).json()
    first = body["passages"][0]
    await client.put(
        f"/api/v1/lessons/{lesson_id}/explanation-links",
        json={
            "links": [
                {"passage_id": first["id"], "segment_id": first["links"][0]["segment_id"]}
            ]
        },
        headers=headers,
    )
    # Index with the same keyword vectors the answer tests will query with:
    # chunk texts contain no "خارجي", so they land on the in-scope axis.
    await create_llm_key(secret="AIza_answer-secret-1234", provider=LlmProvider.gemini)
    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]
    await _index_with_keyword_embedder(lesson_id, vectors)
    return headers, course_id, lesson_id


async def _index_with_keyword_embedder(lesson_id, vectors) -> None:  # type: ignore[no-untyped-def]
    from tests.fakes import FakeKnowledgeQueue

    async with open_db_session() as db:
        lesson = (
            await db.execute(select(Lesson).where(Lesson.id == uuid.UUID(lesson_id)))
        ).scalars().first()
        assert lesson is not None
        from app.services.knowledge import process_index_lesson, queue_lesson_index

        queue = FakeKnowledgeQueue()
        await queue_lesson_index(db, lesson, queue)
        job_id = queue.indexing_jobs[0][1]
    async with open_db_session() as db:
        await process_index_lesson(
            db,
            lesson_id=lesson_id,
            job_id=job_id,
            clients={"gemini": _embedder()},
            vectors=vectors,
        )


def _install_clients(client, embedder, generator) -> None:
    app = client._transport.app  # type: ignore[union-attr]
    clients = {"gemini": embedder, "groq": generator, "openrouter": generator}
    app.dependency_overrides[deps.get_llm_provider_clients] = lambda: clients


async def _pass_gate(client, course_id, *, questions: int = 20) -> dict[str, str]:
    """Record a fully-passed eval run for the course as the admin."""
    await create_llm_key(secret="gsk_answer-secret-1234", provider=LlmProvider.groq)
    await create_user_in_db(
        "gate-admin@example.com", "password123", role=Role.admin
    )
    tokens = await login(client, "gate-admin@example.com", "password123")
    admin_h = {"Authorization": f"Bearer {tokens['access_token']}"}
    async with open_db_session() as db:
        from app.models.user import User

        admin = (
            await db.execute(
                select(User).where(User.email == "gate-admin@example.com")
            )
        ).scalars().first()
        run = await _record_run(db, course_id, admin, questions)
    r = await client.put(
        f"/api/v1/courses/{course_id}/knowledge/eval/{run.id}/grades",
        json={
            "grades": [
                {"result_id": str(row.id), "verdict": "passed"}
                for row in run_results
            ]
        },
        headers=admin_h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["gate_status"] == "passed"
    return admin_h


run_results: list = []


async def _record_run(db, course_id, admin, count: int):
    results = [
        AnswerResult(refused=False, answer="جواب", citations=[]) for _ in range(count)
    ]
    questions = [f"سؤال {i}" for i in range(count)]
    run = await record_eval_run(
        db, course_id=course_id, admin=admin, results=results, questions=questions
    )
    global run_results
    run_results = list(
        (
            await db.execute(
                select(RagEvalResult).where(RagEvalResult.run_id == run.id)
            )
        )
        .scalars()
        .all()
    )
    return run


async def test_ask_is_blocked_until_gate_passes(client) -> None:
    headers, course_id, _lesson_id = await _indexed_course(client)
    _install_clients(client, _embedder(), _generator())

    r = await client.post(
        f"/api/v1/courses/{course_id}/knowledge/ask",
        json={"question": "ما التوحيد؟"},
        headers=headers,
    )
    assert r.status_code == 409
    assert "AI chat is not available yet." in r.text


async def test_ask_returns_grounded_citations_after_gate(client) -> None:
    headers, course_id, lesson_id = await _indexed_course(client)
    await _pass_gate(client, course_id)
    _install_clients(client, _embedder(), _generator())

    r = await client.post(
        f"/api/v1/courses/{course_id}/knowledge/ask",
        json={"question": "ما التوحيد؟"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["refused"] is False
    assert body["answer"] == "التوحيد هو إفراد الله بالعبادة."
    # Fabricated ref S99 was dropped; exactly the valid citation remains.
    assert len(body["citations"]) == 1
    citation = CitationOut(**body["citations"][0])
    assert citation.lesson_id == lesson_id
    assert citation.lesson_title == "درس التوحيد"
    assert citation.page_from == 90
    assert citation.source_type in {"voice", "book"}
    assert isinstance(citation.chunk_index, int)
    assert citation.link.startswith(f"/lessons/{lesson_id}?t=")
    assert "RAW" not in r.text
    assert "خام" not in body["answer"]


async def test_out_of_scope_question_is_refused_before_and_by_model(client) -> None:
    headers, course_id, _lesson_id = await _indexed_course(client)
    await _pass_gate(client, course_id)
    _install_clients(client, _embedder(), _generator())

    r = await client.post(
        f"/api/v1/courses/{course_id}/knowledge/ask",
        json={"question": "سؤال خارجي عن الطب؟"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["refused"] is True
    assert r.json()["citations"] == []


async def test_service_eval_path_bypasses_gate(client) -> None:
    _headers, course_id, _lesson_id = await _indexed_course(client)
    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]
    async with open_db_session() as db:
        result = await answer_course_question(
            db,
            course_id=course_id,
            question="ما التوحيد؟",
            clients={"gemini": _embedder(), "groq": _generator()},
            vectors=vectors,
            enforce_gate=False,
        )
    assert result.refused is False
    assert result.citations


async def test_gate_requires_all_graded_and_pass_rate(client) -> None:
    headers, course_id, _lesson_id = await _indexed_course(client)
    await create_user_in_db("gate-admin2@example.com", "password123", role=Role.admin)
    tokens = await login(client, "gate-admin2@example.com", "password123")
    admin_h = {"Authorization": f"Bearer {tokens['access_token']}"}
    async with open_db_session() as db:
        from app.models.user import User

        admin = (
            await db.execute(select(User).where(User.email == "gate-admin2@example.com"))
        ).scalars().first()
        run = await _record_run(db, course_id, admin, 20)

    # Grade only half -> still pending.
    r = await client.put(
        f"/api/v1/courses/{course_id}/knowledge/eval/{run.id}/grades",
        json={
            "grades": [
                {
                    "result_id": str(row.id),
                    "verdict": "passed",
                    **({"note": "إجابة سليمة"} if index == 0 else {}),
                }
                for index, row in enumerate(run_results[:10])
            ]
        },
        headers=admin_h,
    )
    assert r.json()["gate_status"] == "pending"
    noted = next(row for row in r.json()["run"]["results"] if row["note"])
    assert noted["note"] == "إجابة سليمة"

    # Grade the rest as failed -> pass rate 50% < 80% -> failed gate.
    r = await client.put(
        f"/api/v1/courses/{course_id}/knowledge/eval/{run.id}/grades",
        json={
            "grades": [
                {"result_id": str(row.id), "verdict": "failed"}
                for row in run_results[10:]
            ]
        },
        headers=admin_h,
    )
    assert r.json()["gate_status"] == "failed"

    # Non-admin cannot grade.
    forbidden = await client.put(
        f"/api/v1/courses/{course_id}/knowledge/eval/{run.id}/grades",
        json={"grades": []},
        headers=headers,
    )
    assert forbidden.status_code == 403


async def test_eval_script_records_pending_run(client) -> None:
    _headers, course_id, _lesson_id = await _indexed_course(client)
    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]
    clients = {"gemini": _embedder(), "groq": _generator()}
    async with open_db_session() as db:
        admin = (
            await db.execute(
                select(User).where(User.email == "sheikh-answer@example.com")
            )
        ).scalars().first()
        assert admin is not None
        questions = ["ما التوحيد؟", "سؤال خارجي؟"]
        results = await run_eval_questions(
            db, course_id=course_id, questions=questions, clients=clients, vectors=vectors
        )
        run = await record_eval_run(
            db, course_id=course_id, admin=admin, results=results, questions=questions
        )

    assert results[0].refused is False
    assert results[1].refused is True
    assert run is not None


async def test_empty_model_answer_is_refused(client) -> None:
    headers, course_id, _lesson_id = await _indexed_course(client)
    await _pass_gate(client, course_id)
    _install_clients(client, _embedder(), _generator())

    r = await client.post(
        f"/api/v1/courses/{course_id}/knowledge/ask",
        json={"question": "سؤال إجابة فارغة؟"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["refused"] is True


async def test_gate_needs_twenty_questions(client) -> None:
    _headers, course_id, _lesson_id = await _indexed_course(client)
    await create_user_in_db("gate-admin3@example.com", "password123", role=Role.admin)
    async with open_db_session() as db:
        admin = (
            await db.execute(select(User).where(User.email == "gate-admin3@example.com"))
        ).scalars().first()
        assert admin is not None
        run = await _record_run(db, course_id, admin, 2)
        from app.models.knowledge import EvalVerdict
        from app.services.knowledge import submit_eval_grades

        status = await submit_eval_grades(
            db,
            actor=admin,
            course_id=course_id,
            run_id=str(run.id),
            grades=[(str(row.id), EvalVerdict.passed, None) for row in run_results],
        )
    assert status.value == "failed"
