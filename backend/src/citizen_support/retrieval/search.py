"""Hybrid FNS retrieval. PostgreSQL determines provenance and applicability for both ranks."""

import asyncio
import json
import re
from collections import Counter, OrderedDict
from collections.abc import Sequence
from datetime import date
from math import fsum
from typing import Any, Literal

from prometheus_client import Histogram
from sqlalchemy import text

from citizen_support.core.privacy import REDACTED, mask
from citizen_support.core.schemas import Source
from citizen_support.database.db import engine
from citizen_support.integrations import cloud
from citizen_support.retrieval.index import IndexUnavailable, active_revision
from citizen_support.retrieval.ingest import digest

type Mode = Literal["lexical", "vector", "hybrid"]
type Kind = Literal["service", "guide", "regulation"]
_cache: OrderedDict[str, str] = OrderedDict()
CACHE_LIMIT = 256
db_latency = Histogram("retrieval_db_seconds", "PostgreSQL retrieval latency", ["branch"])
_IDENTIFIER = re.compile(
    r"\b(?:ст(?:атья|\.)?\s*(\d{1,3}(?:\.\d+)?)|(3-ндфл|2-2-уч[её]т|енс|енп|инн))\b", re.I
)

_FILTERS = """
    d.active AND EXISTS (SELECT 1 FROM kb_status WHERE revision=:revision AND space=:space)
    AND d.metadata->>'category'=:category
    AND d.metadata->>'audience'='individual'
    AND (:kind = '' OR d.metadata->>'kind'=:kind)
    AND (:document = '' OR d.code=:document)
    AND (NOT :curated OR c.curated)
    AND ((NOT :regional_only AND d.metadata->>'region' IS NULL)
         OR lower(d.metadata->>'region')=lower(:region))
    AND coalesce(cast(d.metadata->>'from_year' AS int),0)<=:year
    AND coalesce(cast(d.metadata->>'to_year' AS int),9999)>=:year
    AND (NOT :specified OR :year<=extract(year FROM cast(d.metadata->>'reviewed' AS date)))
"""
_PROJECTION = """
    c.source_id, d.code AS document_id, d.metadata->>'title' AS title,
    d.metadata->>'url' AS url, c.section, c.excerpt, c.version, c.curated
"""
_GUIDE = text(f"""
    SELECT {_PROJECTION}
    FROM kb_chunk c JOIN kb_document d ON d.version=c.version
    WHERE {_FILTERS} ORDER BY c.source_id LIMIT 1
""")
_LEXICAL = text(f"""
    WITH input AS (SELECT websearch_to_tsquery('russian',:words) AS terms)
    SELECT {_PROJECTION}
    FROM kb_chunk c JOIN kb_document d ON d.version=c.version CROSS JOIN input
    WHERE {_FILTERS} AND (c.terms @@ input.terms OR
        to_tsvector('russian',d.metadata->>'title') @@ input.terms)
    ORDER BY
        CASE WHEN :code <> '' AND strpos(lower(c.section||' '||c.excerpt),:code)>0 THEN 1 ELSE 0 END DESC,
        ts_rank_cd(c.terms,input.terms,32)+
            ts_rank_cd(to_tsvector('russian',d.metadata->>'title'),input.terms,32) DESC,
        c.source_id LIMIT :depth
""")
_VECTOR = text(f"""
    SELECT {_PROJECTION}
    FROM kb_embedding e
    JOIN kb_chunk c ON e.content_hash=c.content_hash
    JOIN kb_document d ON d.version=c.version
    WHERE {_FILTERS} AND e.space=:space
    ORDER BY e.embedding <=> cast(:vector AS vector), c.source_id
    LIMIT :depth
""")


def fuse(
    *ranks: Sequence[Source],
    k: int = 5,
    constant: int = 60,
    vector_weight: float = 1.0,
    query: str = "",
    diversify: bool = False,
) -> list[Source]:
    """Reciprocal Rank Fusion with each passage contributing at most once per branch."""
    scores: dict[str, float] = {}
    sources: dict[str, Source] = {}
    for branch, rank in enumerate(ranks):
        weight = vector_weight if branch == 1 else 1.0
        seen: set[str] = set()
        for index, source in enumerate(rank, 1):
            key = source.source_id
            if key in seen:
                continue
            seen.add(key)
            scores[key] = scores.get(key, 0) + weight / (constant + index)
            sources[key] = source
    if query:
        # A rare term in the body is more informative than a common word in a title.
        terms = _stems(query)
        matches = {key: terms & _stems(s.excerpt) for key, s in sources.items()}
        frequency = Counter(word for words in matches.values() for word in words)
        for key, words in matches.items():
            scores[key] *= 1 + fsum(1 / frequency[word] ** 0.5 for word in words)
    result: list[Source] = []
    overflow: list[Source] = []
    per_doc: Counter[str] = Counter()
    excerpts: set[str] = set()
    for key in sorted(scores, key=lambda key: -scores[key]):
        source = sources[key]
        if source.excerpt in excerpts:
            continue
        excerpts.add(source.excerpt)
        if diversify and per_doc[source.document_id] >= 2:
            overflow.append(source)
            continue
        per_doc[source.document_id] += 1
        result.append(source)
        if len(result) >= k:
            break
    return (result + overflow)[:k]


def _stems(value: str) -> set[str]:
    return {word[:5] for word in re.findall(r"[а-яa-z]{5,}", value.casefold().replace("ё", "е"))}


async def query_vector(query: str, filters: dict[str, Any]) -> str:
    """The cache never stores raw queries or answers, only digests and serialized vectors."""
    key = digest(json.dumps([query, filters], sort_keys=True, ensure_ascii=False))
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    vector = json.dumps((await cloud.embed([query]))[0], allow_nan=False)
    if REDACTED not in query and len(query) <= 200:
        _cache[key] = vector
        if len(_cache) > CACHE_LIMIT:
            _cache.popitem(last=False)
    return vector


async def _rank(
    branch: Literal["lexical", "vector", "guide"], query: str, filters: dict[str, Any]
) -> list[Source]:
    if branch == "guide":
        sql, params = _GUIDE, filters
    elif branch == "lexical":
        ref = _IDENTIFIER.search(query)
        code = next((group for group in ref.groups() if group), "") if ref else ""
        words = " OR ".join(re.findall(r"\w+(?:-\w+)*", query)[:48])
        params = dict(filters, words=words, code=code.lower())
        sql = _LEXICAL
    else:
        params = dict(filters, vector=await query_vector(query, filters))
        sql = _VECTOR
    with db_latency.labels(branch).time():
        async with engine.connect() as conn:
            rows = (await conn.execute(sql, params)).mappings()
            return [Source.model_validate(row) for row in rows]


async def search(
    query: str,
    *,
    category: str,
    year: int | None = None,
    region: str | None = None,
    regional_only: bool = False,
    document_id: str | None = None,
    curated_only: bool = False,
    kind: Kind | None = None,
    mode: Mode = "hybrid",
    k: int = 5,
) -> list[Source]:
    if not 1 <= k <= 50 or mode not in ("lexical", "vector", "hybrid"):
        raise ValueError("Invalid retrieval mode or depth")
    safe = mask(query).replace("‑", "-").replace("‐", "-")
    if not safe:
        return []
    space = cloud.embedding_space()
    revision = await active_revision(space)
    filters = {
        "revision": revision,
        "space": space,
        "category": category,
        "document": document_id or "",
        "kind": kind or "",
        "curated": curated_only,
        "region": region or "",
        "regional_only": regional_only,
        "specified": year is not None,
        "year": year if year is not None else date.today().year,
        "depth": max(k * 3, 20),
    }
    if mode != "hybrid":
        ranks = [await _rank(mode, safe, filters)]
    elif document_id and curated_only:
        # Exactly one reviewed card per document. No paid embedding is needed to rank it.
        ranks = [await _rank("guide", safe, filters)]
    else:
        async with asyncio.TaskGroup() as group:
            lexical = group.create_task(_rank("lexical", safe, filters))
            vector = group.create_task(_rank("vector", safe, filters))
        ranks = [lexical.result(), vector.result()]
    # A new index may have been published while waiting for the query embedding.
    if revision != await active_revision(space):
        raise IndexUnavailable("Индекс изменился во время поиска. Повторите запрос.")
    if len(ranks) == 2:
        return fuse(*ranks, k=k, constant=3, vector_weight=2, query=safe)
    return fuse(*ranks, k=k)
