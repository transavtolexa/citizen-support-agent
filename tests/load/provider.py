"""Offline-only worker adapter. Never imported by the application itself."""

import asyncio
import json
import math
import random
from pathlib import Path
from typing import Any, Never, TextIO

from prometheus_client import Counter
from pydantic import SecretStr

from citizen_support.agent import evidence, planning
from citizen_support.core.config import settings
from citizen_support.integrations import cloud
from citizen_support.retrieval import search
from citizen_support.workers import runner

rng = random.Random(42)
hits = Counter("load_vector_lookups", "Query-vector cache lookups")
original_take = runner.take
original_vector = search.query_vector


def forbidden(operation: cloud.Operation) -> Never:
    raise RuntimeError("Only offline emulation is permitted")


def sample(p50: float, p95: float) -> float:
    return min(5, rng.lognormvariate(math.log(p50), math.log(p95 / p50) / 1.645))


async def generate(system: str, prompt: str, schema: type, *, model: str | None = None) -> Any:
    async def action() -> Any:
        await asyncio.sleep(sample(0.888, 1.4))
        payload = json.loads(prompt)
        if schema is planning.Plan:
            return schema(intents=planning.local_plan(payload["message"], []))
        answers = []
        for task in payload:
            fields: dict[str, Any]
            if schema is evidence.Proposals:
                # The adapter is used to measure delivery timing, never response quality.
                source = next(p for p in task["passages"] if p["paragraphs"])
                quote, line = next(iter(source["paragraphs"].items()))
                fields = dict(claims=[dict(source_id=source["source_id"], quote=quote, text=line)])
            elif schema is evidence.Verdicts:
                fields = dict(supported=[True] * len(task["claims"]), applicable=True)
            else:
                raise ValueError("Unexpected generation schema")
            answers.append(dict(task_id=task["task_id"], complete=True, conflict=False, **fields))
        return schema(answers=answers)

    return await cloud._call("llm", "simulated", action)


async def embed(inputs: list[str]) -> list[list[float]]:
    async def action() -> list[list[float]]:
        await asyncio.sleep(sample(0.0875, 0.132))
        return [cloud._simulated_vector(value) for value in inputs]

    return await cloud._call("embedding", "simulated", action)


async def vector(query: str, filters: dict[str, Any]) -> str:
    hits.inc()
    return await original_vector(query, filters)


async def main(output: TextIO) -> None:
    if (
        settings.llm_api_key
        or settings.embedding_api_key
        or settings.cloud_base_url != "http://127.0.0.1:1"
    ):
        raise RuntimeError("Worker must be isolated")
    cloud._client = forbidden
    cloud.generate = generate
    cloud.embed = embed
    search.query_vector = vector
    # Only the test process selects the full planning / retrieval / verification path.
    settings.llm_api_key = SecretStr("offline-test-only")

    async def take() -> Any:
        job = await original_take()
        if job:
            output.write(f"{job.id}\t{job.wait}\n")
        return job

    runner.take = take
    await runner.main()


if __name__ == "__main__":
    with Path("/results/worker.tsv").open("a", buffering=1) as output:
        asyncio.run(main(output))
