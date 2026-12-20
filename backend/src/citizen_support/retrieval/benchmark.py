"""Reproducible development probes on a temporary snapshot, never the control split."""

import argparse
import asyncio
import json
from datetime import date
from itertools import batched
from math import ceil
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from citizen_support.core.config import settings
from citizen_support.core.privacy import mask
from citizen_support.core.schemas import Source
from citizen_support.database.db import engine
from citizen_support.integrations import cloud
from citizen_support.retrieval.index import active_revision
from citizen_support.retrieval.ingest import digest
from citizen_support.retrieval.probes import EXTRA, Probe, development
from citizen_support.retrieval.search import fuse, search
from evaluation.metrics.scoring import ranking

DEV = Path("data/evaluation/dev.jsonl")
_TEMP = text("""
    CREATE TEMP TABLE kb_sample ON COMMIT DROP AS
    SELECT c.source_id, d.code AS document_id, d.metadata->>'title' AS title,
        d.metadata->>'url' AS url, c.section, c.excerpt, c.version, c.curated,
        d.metadata->>'category' AS category, e.embedding,
        coalesce(cast(d.metadata->>'from_year' AS int),0) AS since,
        least(coalesce(cast(d.metadata->>'to_year' AS int),9999),
            extract(year FROM cast(d.metadata->>'reviewed' AS date))::int) AS until_year
    FROM kb_document d JOIN kb_chunk c USING(version)
    JOIN kb_embedding e USING(content_hash)
    WHERE d.active AND e.space=:space AND d.metadata->>'audience'='individual'
        AND d.metadata->>'region' IS NULL
""")
_KNN = """
    SELECT source_id,document_id,title,url,section,excerpt,version,curated
    FROM kb_sample WHERE category=:category AND :year BETWEEN since AND until_year
    ORDER BY embedding <=> cast(:vector AS vector) LIMIT 20
"""
type Runs = list[list[Source]]


def stats(times: list[float]) -> dict[str, float]:
    if not times:
        return {}
    result = {"p50": round(median(times), 3)}
    if len(times) >= 20:
        result["p95"] = round(sorted(times)[ceil(0.95 * len(times)) - 1], 3)
    return result


def metrics(cases: list[Probe], runs: Runs, k: int) -> dict[str, float]:
    docs, hits = [], []
    for case, run in zip(cases, runs, strict=True):
        docs.append(ranking({case.document}, [s.document_id for s in run[:k]], k))
        hits.append(next((i for i, s in enumerate(run[:k], 1) if case.supports(s)), 0))
    return {
        "document_recall": mean(r[0] for r in docs),
        "document_mrr": mean(r[1] for r in docs),
        "passage_hit": mean(bool(v) for v in hits),
        "passage_mrr": mean(1 / v if v else 0 for v in hits),
    }


async def nearest(
    conn: AsyncConnection, case: Probe, vector: str, times: list[float], *, hnsw: bool
) -> list[Source]:
    params = {"category": case.category, "vector": vector, "year": case.year or date.today().year}
    if not times:
        plan = " ".join(await conn.scalars(text("EXPLAIN " + _KNN), params))
        if ("bench_hnsw" in plan) != hnsw:
            raise RuntimeError("Не удалось подтвердить план поиска в PostgreSQL")
    start = perf_counter()
    rows = (await conn.execute(text(_KNN), params)).mappings()
    times.append((perf_counter() - start) * 1000)
    return [Source.model_validate(row) for row in rows]


def split_passage(value: str, limit: int = 550) -> list[str]:
    parts = []
    while len(value) > limit:
        cut = max(value.rfind(". ", 0, limit) + 1, value.rfind("\n", 0, limit))
        if cut < limit // 2:
            cut = value.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit
        parts.append(value[:cut].strip())
        value = value[cut:].lstrip()
    return [*parts, value]


async def shorten(conn: AsyncConnection, cache: Path, space: str) -> int:
    """Split only long passages on the temporary copy. Persist no experimental rows."""
    rows = (
        await conn.execute(
            text("""
        SELECT source_id, title, section, excerpt FROM kb_sample
        WHERE NOT curated AND length(excerpt)>550 ORDER BY source_id
    """)
        )
    ).all()
    parts = []
    pending = {}
    for row in rows:
        for i, excerpt in enumerate(split_passage(row.excerpt)):
            payload = f"{row.title}\n{row.section}\n{excerpt}"
            key = digest(space + payload)
            parts.append((row.source_id, i, excerpt, key))
            if not await asyncio.to_thread((cache / key).exists):
                pending[key] = payload
    for batch in batched(pending, 16):
        vectors = await cloud.embed([pending[key] for key in batch])
        for key, vector in zip(batch, vectors, strict=True):
            await asyncio.to_thread((cache / key).write_text, json.dumps(vector, allow_nan=False))
    if parts:
        await conn.execute(
            text("""
            INSERT INTO kb_sample
            SELECT :id,document_id,title,url,section,:excerpt,version,curated,
                   category,cast(:vector AS vector),since,until_year
            FROM kb_sample WHERE source_id=:parent
        """),
            [
                {
                    "id": f"{parent}.{i}",
                    "parent": parent,
                    "excerpt": excerpt,
                    "vector": await asyncio.to_thread((cache / key).read_text),
                }
                for parent, i, excerpt, key in parts
            ],
        )
        await conn.execute(
            text("DELETE FROM kb_sample WHERE source_id = ANY(cast(:ids AS text[]))"),
            {"ids": [row.source_id for row in rows]},
        )
    return len(parts) - len(rows)


async def compare(
    k: int = 5, cache: Path | None = None, *, short_chunks: bool = False
) -> dict[str, Any]:
    if not 1 <= k <= 20:
        raise ValueError("k must be 1..20")
    data = await asyncio.to_thread(DEV.read_bytes)
    cases = development(data) + EXTRA
    space = cloud.embedding_space()
    if not space.startswith("demo:") and not settings.cloud_ledger_file:
        raise RuntimeError("Для облачных проверок задайте CLOUD_LEDGER_FILE")
    revision = await active_revision(space)
    vectors: list[str] = []
    elapsed: dict[str, list[float]] = {
        k: [] for k in ("lexical", "exact", "hnsw", "embedding", "full", "cached_vector_full")
    }
    ranks: dict[str, Runs] = {k: [] for k in ("lexical", "exact", "hnsw")}
    if cache:
        await asyncio.to_thread(cache.mkdir, parents=True, exist_ok=True)
    async with engine.begin() as conn:
        await conn.execute(_TEMP, {"space": space})
        size = await conn.scalar(text("SELECT count(*) FROM kb_sample"))
        await conn.execute(text("ANALYZE kb_sample"))

        async def lexical(case: Probe, query: str) -> list[Source]:
            start = perf_counter()
            hits = await search(query, category=case.category, year=case.year, mode="lexical", k=20)
            elapsed["lexical"].append(1000 * (perf_counter() - start))
            return hits

        async def semantic(case: Probe, query: str, path: Path | None) -> list[Source]:
            if path is not None and await asyncio.to_thread(path.exists):
                vector = await asyncio.to_thread(path.read_text)
            else:
                start = perf_counter()
                vector = json.dumps((await cloud.embed([query]))[0], allow_nan=False)
                elapsed["embedding"].append(1000 * (perf_counter() - start))
                if path:
                    await asyncio.to_thread(path.write_text, vector)
            vectors.append(vector)
            return await nearest(conn, case, vector, elapsed["exact"], hnsw=False)

        for case in cases:
            query = mask(case.question)
            path = cache / digest(space + query) if cache else None
            metric = (
                "cached_vector_full"
                if path is not None and await asyncio.to_thread(path.exists)
                else "full"
            )
            start = perf_counter()
            a, b = await asyncio.gather(lexical(case, query), semantic(case, query, path))
            ranks["lexical"].append(a)
            ranks["exact"].append(b)
            fuse(a, b, k=k)
            elapsed[metric].append(1000 * (perf_counter() - start))
        await conn.execute(
            text("CREATE INDEX bench_hnsw ON kb_sample USING hnsw(embedding vector_cosine_ops)")
        )
        await conn.execute(text("SET LOCAL enable_seqscan = off"))
        await conn.execute(text("SET LOCAL hnsw.ef_search = 128"))
        await conn.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
        for case, vector in zip(cases, vectors, strict=True):
            ranks["hnsw"].append(await nearest(conn, case, vector, elapsed["hnsw"], hnsw=True))
        index_bytes = await conn.scalar(text("SELECT pg_relation_size('bench_hnsw')"))
        short_size = None
        if short_chunks:
            if cache is None:
                raise ValueError("Укажите --cache для повторного использования эмбеддингов")
            await conn.execute(text("DROP INDEX pg_temp.bench_hnsw"))
            await conn.execute(text("SET LOCAL enable_seqscan = on"))
            short_size = size + await shorten(conn, cache, space)
            await conn.execute(text("ANALYZE kb_sample"))
            elapsed["short"] = []
            ranks["short"] = [
                await nearest(conn, case, vector, elapsed["short"], hnsw=False)
                for case, vector in zip(cases, vectors, strict=True)
            ]
    if revision != await active_revision(space):
        raise RuntimeError("Корпус сменился во время проверки")
    for constant, weight in [
        (60, 1.0),
        (10, 1.0),
        (10, 1.25),
        (60, 1.25),
        (10, 0.8),
        (3, 2.0),
        (10, 2.0),
    ]:
        name = f"rrf_{constant}_{weight}"
        ranks[name] = [
            fuse(a, b, k=20, constant=constant, vector_weight=weight)
            for a, b in zip(ranks["lexical"], ranks["exact"], strict=True)
        ]
    for label, boost, diversify in [
        ("rare", True, False),
        ("diverse", False, True),
        ("both", True, True),
    ]:
        ranks[label] = [
            fuse(
                a,
                b,
                k=20,
                constant=3,
                vector_weight=2,
                query=case.question if boost else "",
                diversify=diversify,
            )
            for case, a, b in zip(cases, ranks["lexical"], ranks["exact"], strict=True)
        ]
    return {
        "demo": space.startswith("demo:"),
        "revision": revision,
        "sample_fragments": size,
        "short_fragments": short_size,
        "dev_sha256": digest(data),
        "queries": len(cases),
        "k": k,
        "hnsw_bytes": index_bytes,
        "ms": {key: stats(values) for key, values in elapsed.items()},
        "samples": {key: len(values) for key, values in elapsed.items()},
        "scores": {
            mode: {str(top): metrics(cases, runs, top) for top in sorted({1, 3, 5, 10, k})}
            for mode, runs in ranks.items()
        },
        "passages": {
            mode: {
                case.key: [(s.source_id, case.supports(s)) for s in run[:k]]
                for case, run in zip(cases, runs, strict=True)
            }
            for mode, runs in ranks.items()
        },
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description="Сравнить поиск на справочных вопросах dev")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--short-chunks", action="store_true")
    args = parser.parse_args()
    try:
        report = await compare(args.k, args.cache, short_chunks=args.short_chunks)
        data = json.dumps(report, ensure_ascii=False, indent=2)
        if args.output:
            await asyncio.to_thread(args.output.write_text, data)
        else:
            print(data)
    finally:
        await cloud.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
