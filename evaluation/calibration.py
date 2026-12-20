"""Offline diagnostic of the first turn only, on the frozen development split."""

import argparse
import asyncio
import json
import os
import shutil
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from citizen_support.agent.workflow import respond
from citizen_support.core.config import settings
from citizen_support.database.db import engine
from citizen_support.integrations.cloud import embedding_space
from citizen_support.retrieval.index import active_revision, build
from evaluation.dataset import REGISTRY, ROOT, dataset, digest


async def measure(registry: Path) -> dict[str, object]:
    if (
        settings.llm_api_key
        or settings.embedding_api_key
        or not settings.database_url.endswith("_test")
        or os.getenv("TEST_DATABASE_URL") != settings.database_url
    ):
        raise ValueError(
            "Нужны изолированная база *_test, совпадающий TEST_DATABASE_URL и пустые ключи"
        )
    cases = dataset("dev")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        frozen = root / "sources.json"
        shutil.copyfile(registry, frozen)
        registry_hash = digest(frozen)
        await build(root=root, offline=True)

    space = embedding_space()
    revision = await active_revision(space)
    counts: Counter[str] = Counter()
    mismatches = {}
    for case in cases:
        tasks = await respond(case.prompt, [], [])
        expected: dict[str, list[str]] = {
            "category": [goal.first for goal in case.tasks],
            "subcategory": [goal.subcategory for goal in case.tasks],
            "priority": [goal.priority for goal in case.tasks],
            "decision": ["CLARIFY" if goal.clarify else goal.decision for goal in case.tasks],
        }
        counts["count"] += len(tasks) == len(case.tasks)
        differences = []
        for field, labels in expected.items():
            same = labels == [getattr(task, field) for task in tasks]
            counts[field] += same
            if not same:
                differences.append(field)
        if differences:
            mismatches[case.id] = differences
        required = "ESCALATE" in expected["decision"]
        escalated = any(task.decision == "ESCALATE" for task in tasks)
        counts["mandatory"] += required
        counts["handoff"] += required and escalated
        counts["extra"] += not required and escalated
    if revision != await active_revision(space):
        raise RuntimeError("Индекс изменился во время проверки")
    return {
        "dataset_sha256": digest(ROOT / "dev.jsonl"),
        "registry_sha256": registry_hash,
        "revision": revision,
        "metrics": {"total": len(cases), **counts},
        "mismatches": mismatches,
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--registry", type=Path, default=REGISTRY)
    args = parser.parse_args()
    try:
        report = await measure(args.registry)
        with args.output.open("x", encoding="utf-8") as file:
            json.dump(report, file, ensure_ascii=False, indent=2)
        print(json.dumps(report["metrics"]))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
