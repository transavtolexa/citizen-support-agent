"""Diagnostic retrieval run on development questions. Never reads the control split."""

import argparse
import asyncio
import json
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from citizen_support.core.privacy import mask
from citizen_support.core.schemas import Source
from citizen_support.database.db import engine
from citizen_support.integrations import cloud
from citizen_support.retrieval.ingest import digest
from citizen_support.retrieval.search import fuse, search
from evaluation.metrics.scoring import ranking
from evaluation.schema import Case

DEV = Path("data/evaluation/dev.jsonl")
_TEMP = text("""
    CREATE TEMP TABLE kb_sample ON COMMIT DROP AS
    SELECT c.source_id, d.code AS document_id, d.metadata->>'title' AS title,
        d.metadata->>'url' AS url, c.section, c.excerpt, c.version, c.curated,
        d.metadata->>'category' AS category, e.embedding
    FROM kb_document d JOIN kb_chunk c USING(version)
    JOIN kb_embedding e USING(content_hash)
    WHERE d.active AND e.space=:space AND d.metadata->>'audience'='individual'
        AND d.metadata->>'region' IS NULL
        AND coalesce(cast(d.metadata->>'from_year' AS int),0)<=extract(year FROM current_date)
        AND coalesce(cast(d.metadata->>'to_year' AS int),9999)>=extract(year FROM current_date)
""")
_KNN = """
    SELECT source_id,document_id,title,url,section,excerpt,version,curated
    FROM kb_sample WHERE category=:category
    ORDER BY embedding <=> cast(:vector AS vector) LIMIT :depth
"""


async def _run(
    conn: AsyncConnection, vectors: list[str], cases: list[Case], depth: int, *, hnsw: bool
) -> tuple[list[list[Source]], float]:
    if hnsw:
        await conn.execute(
            text("CREATE INDEX bench_hnsw ON kb_sample USING hnsw(embedding vector_cosine_ops)")
        )
        await conn.execute(text("SET LOCAL enable_seqscan = off"))
        await conn.execute(text("SET LOCAL hnsw.ef_search = 128"))
    runs: list[list[Source]] = []
    times = []
    for case, vector in zip(cases, vectors, strict=True):
        params = {"category": case.tasks[0].category, "vector": vector, "depth": depth}
        if not runs:
            plan = " ".join(await conn.scalars(text("EXPLAIN " + _KNN), params))
            if ("bench_hnsw" in plan) != hnsw:
                raise RuntimeError("Не удалось подтвердить план поиска в PostgreSQL")
        start = perf_counter()
        rows = (await conn.execute(text(_KNN), params)).mappings()
        times.append((perf_counter() - start) * 1000)
        runs.append([Source.model_validate(row) for row in rows])
    return runs, median(times)


async def compare(k: int = 5) -> dict[str, Any]:
    if not 1 <= k <= 20:
        raise ValueError("Ожидается k от 1 до 20")
    data = await asyncio.to_thread(DEV.read_bytes)
    cases = [
        case
        for line in data.splitlines()
        if (case := Case.model_validate_json(line)).group == "reference"
        and len(case.tasks) == 1
        and case.tasks[0].evidence
    ]
    space = cloud.embedding_space()
    depth = max(20, k * 3)
    async with engine.connect() as conn:
        revision = await conn.scalar(text("SELECT revision FROM kb_status"))
        if not revision or not await conn.scalar(
            text("""
            SELECT EXISTS (SELECT 1 FROM kb_chunk c JOIN kb_document d USING(version)
            JOIN kb_embedding e USING(content_hash) WHERE d.active AND e.space=:space)
        """),
            {"space": space},
        ):
            raise RuntimeError("Сначала соберите индекс выбранной модели")
    queries = [mask(case.prompt) for case in cases]
    start = perf_counter()
    vectors = [json.dumps(v) for v in await cloud.embed(queries)]
    elapsed_ms = (perf_counter() - start) * 1000
    lexical = [
        await search(q, category=case.tasks[0].category, mode="lexical", k=depth)
        for q, case in zip(queries, cases, strict=True)
    ]
    async with engine.begin() as conn:
        await conn.execute(_TEMP, {"space": space})
        if revision != await conn.scalar(text("SELECT revision FROM kb_status")):
            raise RuntimeError("Корпус сменился во время проверки")
        size = await conn.scalar(text("SELECT count(*) FROM kb_sample"))
        await conn.execute(text("ANALYZE kb_sample"))
        exact, exact_ms = await _run(conn, vectors, cases, depth, hnsw=False)
        approx, approx_ms = await _run(conn, vectors, cases, depth, hnsw=True)
        index_bytes = await conn.scalar(text("SELECT pg_relation_size('bench_hnsw')"))
    ranks = {
        "lexical": lexical,
        "exact": exact,
        "hnsw": approx,
        "hybrid": [fuse(a, b, k=k) for a, b in zip(lexical, exact, strict=True)],
    }
    scores = {}
    for mode, runs in ranks.items():
        values = [
            ranking(set(case.tasks[0].evidence), [s.document_id for s in run[:k]], k)
            for case, run in zip(cases, runs, strict=True)
        ]
        scores[mode] = {
            "document_recall_at_k": mean(item[0] for item in values),
            "document_mrr_at_k": mean(item[1] for item in values),
            "document_precision_at_k": mean(item[2] for item in values),
            "passages": {
                case.id: [s.source_id for s in run[:k]]
                for case, run in zip(cases, runs, strict=True)
            },
        }
    return {
        "demo": space.startswith("demo:"),
        "space": space,
        "revision": revision,
        "sample_fragments": size,
        "dev_sha256": digest(data),
        "queries": len(cases),
        "k": k,
        "embedding_batch_ms": elapsed_ms,
        "hnsw_bytes": index_bytes,
        "median_db_ms": {"exact": exact_ms, "hnsw": approx_ms},
        "scores": scores,
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description="Сравнить поиск на справочных вопросах dev")
    parser.add_argument("--k", type=int, default=5)
    try:
        report = await compare(parser.parse_args().k)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        await cloud.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
