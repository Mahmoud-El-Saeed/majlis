"""Manual RAG quality gate (ticket 03): answer 20-30 Arabic eval questions
against a course's knowledge base and record a pending run for the admin
to grade in the app. Chat stays unavailable until a pass is recorded.

Usage (from backend/):
    uv run python scripts/eval_rag.py --course-id <uuid> --admin-email a@b.c
        [--questions eval/questions_ar.json] [--out eval-results.json]
        [--arm a|b]

Ticket 04: --arm a answers with neighbour expansion off (radius 0),
--arm b (default) with the serving radius. The run is stamped with
pipeline_version_for("oneshot", radius, PROMPT_VERSION), so only the
serving arm's grades can open chat — an arm-A pass stays closed.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import build_engine
from app.core.llm.providers import build_provider_clients
from app.core.vector_store import build_vector_store
from app.models.user import User
from app.services.knowledge import (
    PROMPT_VERSION,
    pipeline_version_for,
    record_eval_run,
    run_eval_questions,
)


def load_questions(path: Path) -> list[str]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    questions: list[str] = []
    for item in raw:
        text = item["question"] if isinstance(item, dict) else str(item)
        if text.strip():
            questions.append(text.strip())
    return questions


async def main_async(args: argparse.Namespace) -> int:
    questions = load_questions(Path(args.questions))
    if not questions:
        print("No eval questions found.", file=sys.stderr)
        return 2
    settings = get_settings()
    engine = build_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    vectors = build_vector_store(settings.QDRANT_URL, settings.QDRANT_API_KEY)
    radius = 0 if args.arm == "a" else settings.CHAT_EXPAND_RADIUS
    pipeline_version = pipeline_version_for("oneshot", radius, PROMPT_VERSION)
    try:
        async with factory() as db:
            admin = (
                await db.execute(select(User).where(User.email == args.admin_email))
            ).scalars().first()
            if admin is None:
                print(f"No user with email {args.admin_email}.", file=sys.stderr)
                return 2
            results = await run_eval_questions(
                db,
                course_id=args.course_id,
                questions=questions,
                clients=build_provider_clients(),
                vectors=vectors,
                expand_radius=radius,
            )
            run = await record_eval_run(
                db,
                course_id=args.course_id,
                admin=admin,
                results=results,
                questions=questions,
                pipeline_version=pipeline_version,
            )
    finally:
        await vectors.close()
        await engine.dispose()

    payload = {
        "run_id": str(run.id),
        "course_id": args.course_id,
        "arm": args.arm,
        "pipeline_version": pipeline_version,
        "results": [
            {
                "question": question,
                "refused": result.refused,
                "answer": result.answer,
                "citations": result.citations,
            }
            for question, result in zip(questions, results, strict=True)
        ],
    }
    out = Path(args.out)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Recorded eval run {run.id} with {len(results)} answers -> {out}")
    print("Grade each answer in the admin panel; chat unlocks on a pass.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--course-id", required=True)
    parser.add_argument("--admin-email", required=True)
    default_questions = Path(__file__).resolve().parents[1] / "eval" / "questions_ar.json"
    parser.add_argument("--questions", default=str(default_questions))
    parser.add_argument("--out", default="eval-results.json")
    parser.add_argument("--arm", choices=["a", "b"], default="b")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main_async(args)))


if __name__ == "__main__":
    main()
