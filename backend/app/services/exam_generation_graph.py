"""LangGraph workflow for ticket 05 (ADR-0021).

Explicit async StateGraph with real branching: no source content → fail;
structured batch missing → fail; per-question validation drops malformed
items and only an empty validated set fails the run. No checkpointer: the
durable generation job + draft Exam are Postgres rows owned by the caller.
"""

import logging
from collections.abc import Mapping
from typing import Literal, cast

from langgraph.graph import END, START, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm.providers import ProviderClient, ProviderOp
from app.models.exam_generation import ExamGenerationErrorCode
from app.models.llm_key import LlmPurpose
from app.services.exam_generation import (
    GeneratedQuestionBatch,
    GenerationConfig,
    GenerationState,
    SourceBlock,
    ValidatedGeneratedQuestion,
    _build_prompt,
)
from app.services.exam_service import ExamError, check_question_shapes
from app.services.llm_key_service import call_with_key

logger = logging.getLogger(__name__)


def build_generation_graph(
    *,
    db: AsyncSession,
    clients: Mapping[str, ProviderClient],
    provider,
    model_name: str,
    config: GenerationConfig,
    sources: list[SourceBlock],
    settings,
):
    requested = {spec.type: spec for spec in config.specs}
    valid_refs = {source.ref for source in sources}

    async def collect_sources(state: GenerationState) -> dict:
        collected = state.get("sources") or []
        if not collected:
            return {
                "sources": [],
                "error_code": ExamGenerationErrorCode.generation_no_content,
            }
        return {"sources": collected, "error_code": None}

    async def generate(state: GenerationState) -> dict:
        prompt = _build_prompt(config, state.get("sources") or [])
        call = await call_with_key(
            db,
            provider,
            clients,
            purpose=LlmPurpose.generation,
            build_op=lambda _key: ProviderOp(
                kind="chat",
                model=model_name,
                text=prompt,
                max_tokens=settings.EXAM_GENERATION_MAX_TOKENS,
                timeout_sec=settings.EXAM_GENERATION_HTTP_TIMEOUT_SEC,
                temperature=0.2,
                schema=GeneratedQuestionBatch,
            ),
        )
        structured = call.result.structured
        if not isinstance(structured, GeneratedQuestionBatch):
            return {
                "raw_batch": None,
                "error_code": ExamGenerationErrorCode.generation_failed,
            }
        return {"raw_batch": structured, "error_code": None}

    async def validate(state: GenerationState) -> dict:
        batch = state.get("raw_batch")
        if not isinstance(batch, GeneratedQuestionBatch):
            return {
                "questions": [],
                "error_code": ExamGenerationErrorCode.generation_failed,
            }
        remaining = {qtype: spec.count for qtype, spec in requested.items()}
        validated: list[ValidatedGeneratedQuestion] = []
        dropped = 0
        for candidate in batch.questions:
            qtype = (candidate.type or "").strip()
            if qtype not in requested or remaining.get(qtype, 0) <= 0:
                dropped += 1
                continue
            prompt = (candidate.prompt or "").strip()
            if not prompt:
                dropped += 1
                continue
            refs = list(
                dict.fromkeys(
                    ref
                    for ref in (candidate.source_refs or [])
                    if isinstance(ref, str) and ref in valid_refs
                )
            )
            if not refs:
                dropped += 1
                continue
            spec = requested[qtype]
            try:
                options, correct_index, correct_answer, max_score = check_question_shapes(
                    qtype,
                    candidate.options,
                    candidate.correct_index,
                    candidate.correct_answer,
                    spec.score,
                )
            except ExamError:
                dropped += 1
                continue
            validated.append(
                ValidatedGeneratedQuestion(
                    type=cast(Literal["mcq", "tf", "essay"], qtype),
                    prompt=prompt,
                    options=options,
                    correct_index=correct_index,
                    correct_answer=correct_answer,
                    max_score=max_score,
                    source_refs=refs,
                )
            )
            remaining[qtype] -= 1
        if dropped:
            logger.info(
                "Exam generation dropped %d malformed/extra question(s); kept %d",
                dropped,
                len(validated),
            )
        if not validated:
            return {
                "questions": [],
                "error_code": ExamGenerationErrorCode.generation_failed,
            }
        for position, item in enumerate(validated):
            item.position = position
        return {"questions": validated, "error_code": None}

    def _needs_generate(state: GenerationState) -> str:
        return "generate" if state.get("sources") and not state.get("error_code") else END

    def _needs_validate(state: GenerationState) -> str:
        return "validate" if state.get("raw_batch") is not None else END

    graph = StateGraph(GenerationState)  # type: ignore
    graph.add_node("collect_sources", collect_sources)
    graph.add_node("generate", generate)
    graph.add_node("validate", validate)
    graph.add_edge(START, "collect_sources")
    graph.add_conditional_edges(
        "collect_sources", _needs_generate, {"generate": "generate", END: END}
    )
    graph.add_conditional_edges(
        "generate", _needs_validate, {"validate": "validate", END: END}
    )
    graph.add_edge("validate", END)
    return graph.compile()
