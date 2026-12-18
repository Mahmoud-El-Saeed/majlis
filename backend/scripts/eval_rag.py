"""Manual RAG quality gate + agentic-retrieval eval arms (tickets 03/04/07).

Usage (from backend/):
    uv run python scripts/eval_rag.py --course-id <uuid> --admin-email a@b.c
        [--questions eval/questions_ar.json] [--out eval-results.json]
        [--arm a|b|c]

Arms:
  a  oneshot, neighbour expansion radius 0
  b  oneshot, serving radius (settings.CHAT_EXPAND_RADIUS), default
  c  agent graph, serving radius; invoked explicitly for eval even when
     CHAT_AGENT_MODE is off/shadow

Each arm is stamped with pipeline_version_for(mode, radius, PROMPT_VERSION),
so arm C's ``agent-…`` version can never collide with a oneshot serving pass.
Every question is timed and its usage-log window is read around the call so
latency, provider calls and tokens are attributed per answer.
"""

import argparse
import asyncio
import json
import math
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.database import build_engine
from app.core.llm.providers import ProviderClient, build_provider_clients
from app.core.vector_store import VectorStore, build_vector_store
from app.models.llm_key import ATTEMPTED_OUTCOMES, LlmUsageLog
from app.models.user import User
from app.schemas.knowledge import CitationOut
from app.services.knowledge import (
    PROMPT_VERSION,
    AnswerResult,
    pipeline_version_for,
    record_eval_run,
    run_eval_questions,
)

DEFAULT_CATEGORY = "direct_factual"


@dataclass(frozen=True)
class EvalCase:
    question: str
    category: str = DEFAULT_CATEGORY
    expect_refused: bool = False
    expected_evidence: tuple[dict[str, Any], ...] = ()


def load_eval_cases(path: Path) -> list[EvalCase]:
    """Load bare-string and structured eval cases; skip empty entries."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Eval file must contain a JSON list: {path}")
    cases: list[EvalCase] = []
    for item in raw:
        if isinstance(item, str):
            question = item.strip()
            if question:
                cases.append(EvalCase(question=question))
            continue
        if not isinstance(item, dict):
            continue
        raw_question = item.get("question")
        if not isinstance(raw_question, str):
            continue
        question = raw_question.strip()
        if not question:
            continue
        raw_category = item.get("category", DEFAULT_CATEGORY)
        category = (
            raw_category.strip()
            if isinstance(raw_category, str) and raw_category.strip()
            else DEFAULT_CATEGORY
        )
        raw_evidence = item.get("expected_evidence", [])
        evidence = tuple(
            dict(entry)
            for entry in (raw_evidence if isinstance(raw_evidence, list) else [])
            if isinstance(entry, dict)
        )
        cases.append(
            EvalCase(
                question=question,
                category=category,
                expect_refused=bool(item.get("expect_refused", False)),
                expected_evidence=evidence,
            )
        )
    return cases


def load_questions(path: Path) -> list[str]:
    """Backward-compatible list of case question strings."""
    return [case.question for case in load_eval_cases(path)]


@dataclass(frozen=True)
class ArmConfig:
    arm: str
    mode: Literal["oneshot", "agent"]
    radius: int
    pipeline_version: str


def resolve_arm(arm: str, settings: Any) -> ArmConfig:
    if arm == "a":
        mode: Literal["oneshot", "agent"] = "oneshot"
        radius = 0
    elif arm == "b":
        mode = "oneshot"
        radius = settings.CHAT_EXPAND_RADIUS
    elif arm == "c":
        mode = "agent"
        radius = settings.CHAT_EXPAND_RADIUS
    else:
        raise ValueError(f"Unknown eval arm: {arm}")
    return ArmConfig(
        arm=arm,
        mode=mode,
        radius=radius,
        pipeline_version=pipeline_version_for(mode, radius, PROMPT_VERSION),
    )


async def query_attempted_usage(
    db: AsyncSession, *, start: datetime, end: datetime
) -> list[LlmUsageLog]:
    """Attempted provider attempts created in [start, end] (UTC).

    Skip rows (cooldown/quota) are not provider calls and are excluded.
    """
    statement = (
        select(LlmUsageLog)
        .where(
            LlmUsageLog.created_at >= start,
            LlmUsageLog.created_at <= end,
            LlmUsageLog.outcome.in_(ATTEMPTED_OUTCOMES),
        )
        .order_by(LlmUsageLog.created_at)
    )
    return list((await db.execute(statement)).scalars().all())


def _is_attempted(row: LlmUsageLog) -> bool:
    return row.outcome in ATTEMPTED_OUTCOMES


def summarize_usage(rows: Sequence[LlmUsageLog]) -> dict[str, int]:
    attempted = [row for row in rows if _is_attempted(row)]
    return {
        "provider_calls": len(attempted),
        "tokens_in": sum(row.tokens_in or 0 for row in attempted),
        "tokens_out": sum(row.tokens_out or 0 for row in attempted),
    }


def _parse_citation(raw: Any) -> CitationOut | None:
    try:
        return CitationOut.model_validate(raw)
    except (ValidationError, TypeError, AttributeError):
        return None


def _is_valid_server_citation(raw: Any) -> bool:
    citation = _parse_citation(raw)
    if citation is None:
        return False
    return (
        bool(citation.lesson_id.strip())
        and bool(citation.lesson_title.strip())
        and citation.source_type in {"voice", "book"}
        and (
            citation.chunk_index is None
            or (
                isinstance(citation.chunk_index, int)
                and not isinstance(citation.chunk_index, bool)
            )
        )
        and bool(citation.link.strip())
    )


def _citations_valid(result: AnswerResult) -> bool:
    citations = result.citations or []
    if result.refused:
        return not citations
    return bool(citations) and all(_is_valid_server_citation(c) for c in citations)


def _percentile(values: Sequence[float], percentile: float) -> float | None:
    """Nearest-rank percentile (None for an empty sample)."""
    if not values:
        return None
    ordered = sorted(values)
    rank = math.ceil((percentile / 100.0) * len(ordered))
    index = min(max(rank - 1, 0), len(ordered) - 1)
    return float(ordered[index])


def _expected_matches(citation: CitationOut, expected: dict[str, Any]) -> bool:
    return (
        citation.lesson_title == expected.get("lesson_title")
        and citation.source_type == expected.get("source_type")
        and citation.chunk_index == expected.get("chunk_index")
    )


def compute_metrics(
    cases: Sequence[EvalCase],
    results: Sequence[AnswerResult],
    latencies_ms: Sequence[float],
    usage_rows_per_question: Sequence[Sequence[LlmUsageLog]],
) -> dict[str, Any]:
    """Aggregate automatic eval metrics.

    citation_validity: fraction of answers whose citation set is valid. A
    refused answer is valid only when it carries no citations. A non-refused
    answer is valid only when it has at least one citation and every citation
    parses as ``CitationOut`` with non-blank server-built fields (lesson_id,
    lesson_title, source_type in {voice, book}, int or None chunk_index, link).
    Linked book↔voice explanation segments are valid citations with a null
    chunk_index; expected-chunk recall still only matches indexed chunks.

    expected_chunk_recall: fraction of expected evidence items matched by a
    parsed citation on the full (lesson_title, source_type, chunk_index) tuple;
    ``None`` when the run has no expected evidence.

    refusal_precision/refusal_recall: against ``case.expect_refused``; 0.0
    when their denominator is zero, with raw TP/FP/FN/TN counts included.

    latency_p50_ms/latency_p95_ms: nearest-rank percentiles of per-question
    latency. Provider totals count only attempted usage-log rows (skips are
    not provider calls).
    """
    if not (
        len(cases)
        == len(results)
        == len(latencies_ms)
        == len(usage_rows_per_question)
    ):
        raise ValueError("cases, results, latencies and usage rows must align")

    def aggregate(indices: Sequence[int]) -> dict[str, Any]:
        count = len(indices)
        valid_citations = sum(
            1 for i in indices if _citations_valid(results[i])
        )
        citation_validity = valid_citations / count if count else 0.0

        expected_total = 0
        expected_matched = 0
        for i in indices:
            expected_items = cases[i].expected_evidence
            if not expected_items:
                continue
            parsed = [
                citation
                for raw in (results[i].citations or [])
                if (citation := _parse_citation(raw)) is not None
            ]
            for expected in expected_items:
                expected_total += 1
                if any(_expected_matches(c, expected) for c in parsed):
                    expected_matched += 1
        expected_chunk_recall = (
            expected_matched / expected_total if expected_total else None
        )

        tp = fp = fn = tn = 0
        answered = 0
        refused = 0
        for i in indices:
            predicted_refused = results[i].refused
            actual_refused = cases[i].expect_refused
            if predicted_refused:
                refused += 1
            else:
                answered += 1
            if predicted_refused and actual_refused:
                tp += 1
            elif predicted_refused and not actual_refused:
                fp += 1
            elif not predicted_refused and actual_refused:
                fn += 1
            else:
                tn += 1
        refusal_precision = tp / (tp + fp) if (tp + fp) else 0.0
        refusal_recall = tp / (tp + fn) if (tp + fn) else 0.0

        subset_latencies = [float(latencies_ms[i]) for i in indices]
        usage = summarize_usage(
            [
                row
                for i in indices
                for row in (usage_rows_per_question[i] or [])
            ]
        )
        return {
            "count": count,
            "answered": answered,
            "refused": refused,
            "citation_validity": citation_validity,
            "expected_chunk_recall": expected_chunk_recall,
            "refusal_precision": refusal_precision,
            "refusal_recall": refusal_recall,
            "refusal_tp": tp,
            "refusal_fp": fp,
            "refusal_fn": fn,
            "refusal_tn": tn,
            "latency_p50_ms": _percentile(subset_latencies, 50),
            "latency_p95_ms": _percentile(subset_latencies, 95),
            "provider_calls_total": usage["provider_calls"],
            "tokens_in_total": usage["tokens_in"],
            "tokens_out_total": usage["tokens_out"],
        }

    all_indices = list(range(len(cases)))
    metrics = aggregate(all_indices)

    by_category: dict[str, dict[str, Any]] = {}
    seen_categories: list[str] = []
    for case in cases:
        if case.category not in seen_categories:
            seen_categories.append(case.category)
    for category in seen_categories:
        indices = [i for i, case in enumerate(cases) if case.category == category]
        bucket = aggregate(indices)
        by_category[category] = {
            "count": bucket["count"],
            "answered": bucket["answered"],
            "refused": bucket["refused"],
            "citation_validity": bucket["citation_validity"],
            "expected_chunk_recall": bucket["expected_chunk_recall"],
            "refusal_precision": bucket["refusal_precision"],
            "refusal_recall": bucket["refusal_recall"],
            "refusal_tp": bucket["refusal_tp"],
            "refusal_fp": bucket["refusal_fp"],
            "refusal_fn": bucket["refusal_fn"],
            "refusal_tn": bucket["refusal_tn"],
            "latency_p95_ms": bucket["latency_p95_ms"],
            "provider_calls_total": bucket["provider_calls_total"],
            "tokens_in_total": bucket["tokens_in_total"],
            "tokens_out_total": bucket["tokens_out_total"],
        }
    metrics["by_category"] = by_category
    return metrics


async def _answer_cases(
    db: AsyncSession,
    *,
    course_id: str,
    cases: Sequence[EvalCase],
    clients: Mapping[str, ProviderClient],
    vectors: VectorStore,
    mode: Literal["oneshot", "agent"],
    radius: int,
) -> tuple[list[AnswerResult], list[float], list[list[LlmUsageLog]]]:
    results: list[AnswerResult] = []
    latencies_ms: list[float] = []
    usage_rows_per_question: list[list[LlmUsageLog]] = []
    for case in cases:
        started_at = datetime.now(UTC)
        started = time.perf_counter()
        batch = await run_eval_questions(
            db,
            course_id=course_id,
            questions=[case.question],
            clients=clients,
            vectors=vectors,
            expand_radius=radius,
            mode=mode,
        )
        latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
        ended_at = datetime.now(UTC)
        rows = await query_attempted_usage(db, start=started_at, end=ended_at)
        results.append(batch[0])
        latencies_ms.append(latency_ms)
        usage_rows_per_question.append(rows)
    return results, latencies_ms, usage_rows_per_question


def _format_metric(value: float | int | None, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


async def main_async(args: argparse.Namespace) -> int:
    cases = load_eval_cases(Path(args.questions))
    if not cases:
        print("No eval questions found.", file=sys.stderr)
        return 2
    settings = get_settings()
    arm = getattr(args, "arm", "b")
    config = resolve_arm(arm, settings)
    if config.mode == "agent" and settings.CHAT_AGENT_MODE not in ("shadow", "on"):
        print(
            "Note: arm C invokes the agent graph explicitly for eval; "
            f"CHAT_AGENT_MODE={settings.CHAT_AGENT_MODE!r} is not 'shadow'/'on'.",
            file=sys.stderr,
        )
    engine = build_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    vectors = build_vector_store(settings.QDRANT_URL, settings.QDRANT_API_KEY)
    questions = [case.question for case in cases]
    try:
        async with factory() as db:
            admin = (
                await db.execute(select(User).where(User.email == args.admin_email))
            ).scalars().first()
            if admin is None:
                print(f"No user with email {args.admin_email}.", file=sys.stderr)
                return 2
            results, latencies_ms, usage_rows_per_question = await _answer_cases(
                db,
                course_id=args.course_id,
                cases=cases,
                clients=build_provider_clients(),
                vectors=vectors,
                mode=config.mode,
                radius=config.radius,
            )
            run = await record_eval_run(
                db,
                course_id=args.course_id,
                admin=admin,
                results=results,
                questions=questions,
                pipeline_version=config.pipeline_version,
            )
    finally:
        await vectors.close()
        await engine.dispose()

    metrics = compute_metrics(
        cases, results, latencies_ms, usage_rows_per_question
    )
    payload_results: list[dict[str, Any]] = []
    for case, result, latency_ms, usage_rows in zip(
        cases, results, latencies_ms, usage_rows_per_question, strict=True
    ):
        usage = summarize_usage(usage_rows)
        payload_results.append(
            {
                "question": case.question,
                "category": case.category,
                "expect_refused": case.expect_refused,
                "expected_evidence": list(case.expected_evidence),
                "refused": result.refused,
                "answer": result.answer,
                "citations": result.citations,
                "latency_ms": latency_ms,
                "provider_calls": usage["provider_calls"],
                "tokens_in": usage["tokens_in"],
                "tokens_out": usage["tokens_out"],
            }
        )
    payload = {
        "run_id": str(run.id),
        "course_id": args.course_id,
        "arm": arm,
        "mode": config.mode,
        "pipeline_version": config.pipeline_version,
        "metrics": metrics,
        "results": payload_results,
    }
    out = Path(args.out)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Recorded eval run {run.id} with {len(results)} answers "
        f"(arm {arm}, mode {config.mode}, pipeline {config.pipeline_version}) -> {out}"
    )
    print(
        "Metrics: "
        f"citation_validity={_format_metric(metrics['citation_validity'])} "
        f"expected_chunk_recall={_format_metric(metrics['expected_chunk_recall'])} "
        f"refusal_precision={_format_metric(metrics['refusal_precision'])} "
        f"refusal_recall={_format_metric(metrics['refusal_recall'])} "
        f"latency_p95_ms={_format_metric(metrics['latency_p95_ms'], 1)} "
        f"provider_calls_total={metrics['provider_calls_total']} "
        f"tokens_in_total={metrics['tokens_in_total']} "
        f"tokens_out_total={metrics['tokens_out_total']}"
    )
    print("Grade each answer in the admin panel; chat unlocks on a pass.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--course-id", required=True)
    parser.add_argument("--admin-email", required=True)
    default_questions = Path(__file__).resolve().parents[1] / "eval" / "questions_ar.json"
    parser.add_argument("--questions", default=str(default_questions))
    parser.add_argument("--out", default="eval-results.json")
    parser.add_argument("--arm", choices=["a", "b", "c"], default="b")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main_async(args)))


if __name__ == "__main__":
    main()
