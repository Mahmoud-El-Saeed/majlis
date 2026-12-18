"""Ticket 07 enablement eval gate: structured set, metrics, arms, usage windows."""

import argparse
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine

import scripts.eval_rag as eval_rag
from app.models.knowledge import RagEvalResult, RagEvalRun
from app.models.llm_key import (
    LlmCallOutcome,
    LlmProvider,
    LlmPurpose,
    LlmUsageLog,
)
from app.models.user import Role
from app.services.knowledge import PROMPT_VERSION, AnswerResult, pipeline_version_for
from scripts.eval_rag import (
    EvalCase,
    compute_metrics,
    load_eval_cases,
    load_questions,
    main_async,
    query_attempted_usage,
    resolve_arm,
    summarize_usage,
)
from tests.conftest import TEST_DATABASE_URL
from tests.fakes import FakeVectorStore
from tests.helpers import create_user_in_db, open_db_session, teacher_with_course

ALL_CATEGORIES = {
    "direct_factual",
    "continuation",
    "colloquial",
    "book_voice_bridge",
    "multi_lesson",
    "out_of_scope",
}
ALLOWED_TITLES = {"التوحيد", "أركان الصلاة", "آداب طالب العلم"}


def _citation(
    *,
    lesson_title: str = "التوحيد",
    source_type: str = "voice",
    chunk_index: int | None = 0,
    lesson_id: str = "lesson-1",
    link: str = "/lessons/lesson-1",
) -> dict[str, Any]:
    return {
        "lesson_id": lesson_id,
        "lesson_title": lesson_title,
        "page_from": None,
        "page_to": None,
        "source_type": source_type,
        "chunk_index": chunk_index,
        "start_ms": None,
        "link": link,
    }


def _usage_row(
    outcome: LlmCallOutcome,
    *,
    tokens_in: int | None = None,
    tokens_out: int | None = None,
    created_at: datetime | None = None,
) -> LlmUsageLog:
    return LlmUsageLog(
        call_id=uuid.uuid4(),
        key_id=None,
        provider=LlmProvider.groq,
        model="test-model",
        purpose=LlmPurpose.generation,
        outcome=outcome,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        created_at=created_at,
    )


def test_load_eval_cases_handles_strings_dicts_and_skips_empty(tmp_path: Path) -> None:
    path = tmp_path / "questions.json"
    path.write_text(
        json.dumps(
            [
                "  ما تعريف التوحيد؟  ",
                {"question": "  ما أركان الصلاة؟ ", "category": "continuation"},
                {
                    "question": "ما هي عاصمة اليابان؟",
                    "category": "out_of_scope",
                    "expect_refused": True,
                    "expected_evidence": [],
                },
                {"question": "   "},
                "",
                None,
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    cases = load_eval_cases(path)
    assert [case.question for case in cases] == [
        "ما تعريف التوحيد؟",
        "ما أركان الصلاة؟",
        "ما هي عاصمة اليابان؟",
    ]
    assert cases[0].category == "direct_factual"
    assert cases[0].expect_refused is False
    assert cases[0].expected_evidence == ()
    assert cases[1].category == "continuation"
    assert cases[2].expect_refused is True
    assert cases[2].expected_evidence == ()
    assert load_questions(path) == [
        "ما تعريف التوحيد؟",
        "ما أركان الصلاة؟",
        "ما هي عاصمة اليابان؟",
    ]


def test_questions_ar_covers_all_categories_with_valid_evidence_shape() -> None:
    path = Path(__file__).resolve().parents[1] / "eval" / "questions_ar.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert sum(isinstance(item, str) for item in raw) >= 25
    structured = [item for item in raw if isinstance(item, dict)]
    assert len(structured) >= 12

    counts = {category: 0 for category in ALL_CATEGORIES}
    for item in structured:
        category = item["category"]
        assert category in ALL_CATEGORIES
        counts[category] += 1
        assert isinstance(item["question"], str) and item["question"].strip()
        assert isinstance(item["expect_refused"], bool)
        evidence = item["expected_evidence"]
        assert isinstance(evidence, list)
        if category == "out_of_scope":
            assert item["expect_refused"] is True
            assert evidence == []
        else:
            assert item["expect_refused"] is False
            assert evidence
        for entry in evidence:
            assert set(entry) == {"lesson_title", "source_type", "chunk_index"}
            assert entry["lesson_title"] in ALLOWED_TITLES
            assert entry["source_type"] in {"voice", "book"}
            assert isinstance(entry["chunk_index"], int)
            assert not isinstance(entry["chunk_index"], bool)
            assert entry["chunk_index"] in {0, 1}
    assert all(count >= 2 for count in counts.values())
    assert set(counts) == ALL_CATEGORIES

    cases = load_eval_cases(path)
    assert len(cases) == len(raw)
    assert {case.category for case in cases} >= ALL_CATEGORIES


def test_expected_chunk_recall_requires_full_tuple_match() -> None:
    case = EvalCase(
        question="س",
        category="book_voice_bridge",
        expected_evidence=(
            {"lesson_title": "التوحيد", "source_type": "voice", "chunk_index": 0},
            {"lesson_title": "أركان الصلاة", "source_type": "book", "chunk_index": 1},
        ),
    )
    result = AnswerResult(
        refused=False,
        answer="جواب",
        citations=[
            _citation(lesson_title="التوحيد", source_type="voice", chunk_index=0),
            # chunk_index mismatch for the second expected item
            _citation(lesson_title="أركان الصلاة", source_type="book", chunk_index=0),
            # source mismatch
            _citation(lesson_title="أركان الصلاة", source_type="voice", chunk_index=1),
            # lesson mismatch
            _citation(lesson_title="التوحيد", source_type="book", chunk_index=1),
        ],
    )
    metrics = compute_metrics([case], [result], [12.5], [[]])
    assert metrics["expected_chunk_recall"] == pytest.approx(0.5)


def test_expected_chunk_recall_is_none_without_expected_evidence() -> None:
    case = EvalCase(question="س")
    result = AnswerResult(refused=False, answer="ج", citations=[_citation()])
    metrics = compute_metrics([case], [result], [1.0], [[]])
    assert metrics["expected_chunk_recall"] is None


def test_refusal_precision_recall_with_confusion_counts() -> None:
    cases = [
        EvalCase(question="1", category="out_of_scope", expect_refused=True),
        EvalCase(question="2", category="out_of_scope", expect_refused=True),
        EvalCase(question="3", category="direct_factual", expect_refused=False),
        EvalCase(question="4", category="direct_factual", expect_refused=False),
    ]
    results = [
        AnswerResult(refused=True, answer=None, citations=[]),  # TP
        AnswerResult(refused=False, answer="ج", citations=[_citation()]),  # FN
        AnswerResult(refused=True, answer=None, citations=[]),  # FP
        AnswerResult(refused=False, answer="ج", citations=[_citation()]),  # TN
    ]
    metrics = compute_metrics(cases, results, [1.0, 2.0, 3.0, 4.0], [[]] * 4)
    assert metrics["refusal_precision"] == pytest.approx(0.5)
    assert metrics["refusal_recall"] == pytest.approx(0.5)
    assert metrics["refusal_tp"] == 1
    assert metrics["refusal_fp"] == 1
    assert metrics["refusal_fn"] == 1
    assert metrics["refusal_tn"] == 1
    assert metrics["answered"] == 2
    assert metrics["refused"] == 2


def test_refusal_metrics_zero_denominators_are_zero() -> None:
    cases = [EvalCase(question="1"), EvalCase(question="2")]
    results = [
        AnswerResult(refused=False, answer="ج", citations=[_citation()]),
        AnswerResult(refused=False, answer="ج", citations=[_citation()]),
    ]
    metrics = compute_metrics(cases, results, [1.0, 2.0], [[], []])
    assert metrics["refusal_precision"] == 0.0
    assert metrics["refusal_recall"] == 0.0
    assert metrics["refusal_tp"] == 0
    assert metrics["refusal_fp"] == 0
    assert metrics["refusal_fn"] == 0
    assert metrics["refusal_tn"] == 2


def test_citation_validity_checks_citations_and_refusals() -> None:
    cases = [EvalCase(question=str(i)) for i in range(6)]
    results = [
        AnswerResult(refused=True, answer=None, citations=[]),  # valid
        AnswerResult(refused=False, answer="ج", citations=[_citation()]),  # valid
        AnswerResult(
            refused=False,
            answer="ج",
            citations=[_citation(chunk_index=None)],  # valid linked explanation
        ),
        AnswerResult(
            refused=False, answer="ج", citations=[{"lesson_id": "x"}]
        ),  # invalid parse/shape
        AnswerResult(refused=False, answer="ج", citations=[]),  # invalid empty
        AnswerResult(
            refused=True, answer=None, citations=[_citation()]
        ),  # invalid refused with citations
    ]
    metrics = compute_metrics(cases, results, [1.0] * 6, [[]] * 6)
    assert metrics["citation_validity"] == pytest.approx(3 / 6)
    assert metrics["by_category"]["direct_factual"]["citation_validity"] == pytest.approx(
        3 / 6
    )


def test_latency_percentiles_use_nearest_rank() -> None:
    cases = [EvalCase(question=str(i)) for i in range(10)]
    results = [AnswerResult(refused=True, answer=None, citations=[]) for _ in range(10)]
    latencies = [float(value) for value in range(10, 110, 10)]
    metrics = compute_metrics(cases, results, latencies, [[]] * 10)
    assert metrics["latency_p50_ms"] == 50.0
    assert metrics["latency_p95_ms"] == 100.0
    assert metrics["by_category"]["direct_factual"]["latency_p95_ms"] == 100.0


def test_by_category_metrics_and_attempted_usage_sums() -> None:
    evidence = {"lesson_title": "التوحيد", "source_type": "voice", "chunk_index": 0}
    cases = [
        EvalCase(
            question="1",
            category="direct_factual",
            expected_evidence=(evidence,),
        ),
        EvalCase(
            question="2",
            category="direct_factual",
            expected_evidence=(evidence,),
        ),
        EvalCase(question="3", category="out_of_scope", expect_refused=True),
    ]
    results = [
        AnswerResult(refused=False, answer="ج", citations=[_citation()]),
        AnswerResult(refused=False, answer="ج", citations=[_citation()]),
        AnswerResult(refused=True, answer=None, citations=[]),
    ]
    usage_rows = [
        [
            _usage_row(
                LlmCallOutcome.success, tokens_in=100, tokens_out=20
            ),
            _usage_row(LlmCallOutcome.skipped_cooldown),
        ],
        [
            _usage_row(LlmCallOutcome.provider_error),
            _usage_row(LlmCallOutcome.success, tokens_in=50, tokens_out=10),
        ],
        [
            _usage_row(LlmCallOutcome.skipped_quota),
            _usage_row(LlmCallOutcome.rate_limited),
        ],
    ]
    latencies = [10.0, 20.0, 30.0]
    metrics = compute_metrics(cases, results, latencies, usage_rows)
    assert metrics["provider_calls_total"] == 4
    assert metrics["tokens_in_total"] == 150
    assert metrics["tokens_out_total"] == 30
    assert metrics["latency_p95_ms"] == 30.0
    assert metrics["expected_chunk_recall"] == pytest.approx(1.0)

    factual = metrics["by_category"]["direct_factual"]
    assert factual["count"] == 2
    assert factual["answered"] == 2
    assert factual["refused"] == 0
    assert factual["citation_validity"] == 1.0
    assert factual["expected_chunk_recall"] == 1.0
    assert factual["refusal_tp"] == 0
    assert factual["refusal_fp"] == 0
    assert factual["refusal_fn"] == 0
    assert factual["refusal_tn"] == 2
    assert factual["latency_p95_ms"] == 20.0
    assert factual["provider_calls_total"] == 3
    assert factual["tokens_in_total"] == 150
    assert factual["tokens_out_total"] == 30

    oos = metrics["by_category"]["out_of_scope"]
    assert oos["count"] == 1
    assert oos["answered"] == 0
    assert oos["refused"] == 1
    assert oos["citation_validity"] == 1.0
    assert oos["expected_chunk_recall"] is None
    assert oos["refusal_precision"] == 1.0
    assert oos["refusal_recall"] == 1.0
    assert oos["refusal_tp"] == 1
    assert oos["latency_p95_ms"] == 30.0
    assert oos["provider_calls_total"] == 1
    assert oos["tokens_in_total"] == 0
    assert oos["tokens_out_total"] == 0
    assert summarize_usage(usage_rows[0]) == {
        "provider_calls": 1,
        "tokens_in": 100,
        "tokens_out": 20,
    }


def test_arm_pipeline_versions_are_distinct_and_mode_prefixed() -> None:
    settings = SimpleNamespace(CHAT_EXPAND_RADIUS=2, CHAT_AGENT_MODE="shadow")
    configs = {arm: resolve_arm(arm, settings) for arm in ("a", "b", "c")}
    assert configs["a"].mode == "oneshot"
    assert configs["a"].radius == 0
    assert configs["b"].mode == "oneshot"
    assert configs["b"].radius == 2
    assert configs["c"].mode == "agent"
    assert configs["c"].radius == 2
    assert configs["a"].pipeline_version == pipeline_version_for(
        "oneshot", 0, PROMPT_VERSION
    )
    assert configs["b"].pipeline_version == pipeline_version_for(
        "oneshot", 2, PROMPT_VERSION
    )
    assert configs["c"].pipeline_version == pipeline_version_for(
        "agent", 2, PROMPT_VERSION
    )
    assert configs["a"].pipeline_version.startswith("oneshot-")
    assert configs["b"].pipeline_version.startswith("oneshot-")
    assert configs["c"].pipeline_version.startswith("agent-")
    assert len({config.pipeline_version for config in configs.values()}) == 3
    assert configs["c"].pipeline_version != pipeline_version_for(
        "oneshot", 2, PROMPT_VERSION
    )
    with pytest.raises(ValueError):
        resolve_arm("d", settings)


async def test_query_attempted_usage_filters_outcomes_and_window(client) -> None:
    start = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    end = start + timedelta(minutes=1)
    rows = [
        _usage_row(LlmCallOutcome.success, created_at=start),
        _usage_row(
            LlmCallOutcome.provider_error, created_at=start + timedelta(seconds=10)
        ),
        _usage_row(
            LlmCallOutcome.network_error, created_at=start + timedelta(seconds=5)
        ),
        _usage_row(
            LlmCallOutcome.client_error, created_at=start + timedelta(seconds=7)
        ),
        _usage_row(LlmCallOutcome.rate_limited, created_at=end),
        _usage_row(
            LlmCallOutcome.skipped_cooldown, created_at=start + timedelta(seconds=20)
        ),
        _usage_row(
            LlmCallOutcome.skipped_quota, created_at=start + timedelta(seconds=25)
        ),
        _usage_row(
            LlmCallOutcome.success, created_at=start - timedelta(seconds=1)
        ),
        _usage_row(
            LlmCallOutcome.success, created_at=end + timedelta(seconds=1)
        ),
    ]
    expected_call_ids = {rows[index].call_id for index in (0, 1, 2, 3, 4)}
    async with open_db_session() as db:
        db.add_all(rows)
        await db.commit()
        found = await query_attempted_usage(db, start=start, end=end)
        assert {row.call_id for row in found} == expected_call_ids
        assert len(found) == 5


async def test_cli_arms_pass_mode_radius_version_and_write_metrics(
    client, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
) -> None:
    await create_user_in_db("eval-cli-admin@example.com", "password123", role=Role.admin)
    _tokens, _headers, course_id = await teacher_with_course(
        client, "eval-cli-teacher@example.com"
    )
    questions_path = tmp_path / "questions.json"
    questions_path.write_text(
        json.dumps(
            [
                {
                    "question": "ما تعريف التوحيد؟",
                    "category": "direct_factual",
                    "expect_refused": False,
                    "expected_evidence": [
                        {
                            "lesson_title": "التوحيد",
                            "source_type": "voice",
                            "chunk_index": 0,
                        }
                    ],
                },
                {
                    "question": "ما هي عاصمة اليابان؟",
                    "category": "out_of_scope",
                    "expect_refused": True,
                    "expected_evidence": [],
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    results_by_question = {
        "ما تعريف التوحيد؟": AnswerResult(
            refused=False,
            answer="التوحيد هو إفراد الله بالعبادة.",
            citations=[_citation()],
        ),
        "ما هي عاصمة اليابان؟": AnswerResult(
            refused=True, answer=None, citations=[]
        ),
    }
    calls: list[dict[str, Any]] = []

    async def fake_run_eval_questions(
        db,
        *,
        course_id: str,
        questions: list[str],
        clients: Any,
        vectors: Any,
        expand_radius: int | None = None,
        mode: str = "oneshot",
    ) -> list[AnswerResult]:
        results: list[AnswerResult] = []
        for question in questions:
            calls.append(
                {
                    "course_id": course_id,
                    "question": question,
                    "mode": mode,
                    "expand_radius": expand_radius,
                    "clients": clients,
                    "vectors": vectors,
                }
            )
            db.add(
                _usage_row(
                    LlmCallOutcome.success, tokens_in=7, tokens_out=3
                )
            )
            db.add(_usage_row(LlmCallOutcome.skipped_quota))
            results.append(results_by_question[question])
        await db.commit()
        return results

    monkeypatch.setattr(eval_rag, "run_eval_questions", fake_run_eval_questions)
    monkeypatch.setattr(eval_rag, "build_provider_clients", lambda: {})
    vectors = FakeVectorStore()
    monkeypatch.setattr(
        eval_rag, "build_vector_store", lambda _url, _key: vectors
    )

    def fake_build_engine() -> Any:
        return create_async_engine(TEST_DATABASE_URL, future=True)

    monkeypatch.setattr(eval_rag, "build_engine", fake_build_engine)
    monkeypatch.setenv("CHAT_EXPAND_RADIUS", "2")
    monkeypatch.setenv("CHAT_AGENT_MODE", "off")

    expected = {
        "a": ("oneshot", 0),
        "b": ("oneshot", 2),
        "c": ("agent", 2),
    }
    for arm, (mode, radius) in expected.items():
        calls.clear()
        out_path = tmp_path / f"eval-{arm}.json"
        args = argparse.Namespace(
            course_id=course_id,
            admin_email="eval-cli-admin@example.com",
            questions=str(questions_path),
            out=str(out_path),
            arm=arm,
        )
        assert await main_async(args) == 0
        captured = capsys.readouterr()
        if arm == "c":
            assert "CHAT_AGENT_MODE" in captured.err
        else:
            assert "CHAT_AGENT_MODE" not in captured.err

        assert len(calls) == 2
        assert all(call["course_id"] == course_id for call in calls)
        assert all(call["mode"] == mode for call in calls)
        assert all(call["expand_radius"] == radius for call in calls)
        assert {call["question"] for call in calls} == set(results_by_question)

        payload = json.loads(out_path.read_text(encoding="utf-8"))
        version = pipeline_version_for(mode, radius, PROMPT_VERSION)
        assert payload["arm"] == arm
        assert payload["mode"] == mode
        assert payload["course_id"] == course_id
        assert payload["pipeline_version"] == version
        assert version.startswith("agent-" if arm == "c" else "oneshot-")
        metrics = payload["metrics"]
        assert metrics["citation_validity"] == pytest.approx(1.0)
        assert metrics["expected_chunk_recall"] == pytest.approx(1.0)
        assert metrics["refusal_precision"] == pytest.approx(1.0)
        assert metrics["refusal_recall"] == pytest.approx(1.0)
        assert metrics["provider_calls_total"] == 2
        assert metrics["tokens_in_total"] == 14
        assert metrics["tokens_out_total"] == 6
        assert metrics["latency_p95_ms"] is not None
        assert set(metrics["by_category"]) == {"direct_factual", "out_of_scope"}
        assert len(payload["results"]) == 2
        for row in payload["results"]:
            assert row["category"] in {"direct_factual", "out_of_scope"}
            assert row["provider_calls"] == 1
            assert row["tokens_in"] == 7
            assert row["tokens_out"] == 3
            assert isinstance(row["latency_ms"], (int, float))
            assert "expected_evidence" in row
        assert str(out_path) in captured.out
        assert "citation_validity" in captured.out

        async with open_db_session() as db:
            run = (
                await db.execute(
                    select(RagEvalRun).where(
                        RagEvalRun.id == uuid.UUID(payload["run_id"])
                    )
                )
            ).scalars().first()
            assert run is not None
            assert run.pipeline_version == version
            stored_results = list(
                (
                    await db.execute(
                        select(RagEvalResult).where(
                            RagEvalResult.run_id == run.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(stored_results) == 2
