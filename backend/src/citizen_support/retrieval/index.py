"""Publish an immutable FNS corpus only after every vector is durable."""

import asyncio
import json
from itertools import batched
from pathlib import Path

import structlog
from sqlalchemy import text

from citizen_support.core.logging import configure
from citizen_support.database.db import engine
from citizen_support.integrations import cloud
from citizen_support.retrieval.ingest import ROOT, Prepared, arguments, collect, digest

log = structlog.get_logger(__name__)
BATCH_SIZE = 16
LOCK_ID = 542817002


class IndexUnavailable(RuntimeError):
    """A temporary index condition, distinct from a successful search with no hits."""


async def active_revision(space: str) -> str:
    async with engine.connect() as conn:
        revision = await conn.scalar(
            text("SELECT revision FROM kb_status WHERE space=:space"), {"space": space}
        )
    if not revision:
        raise IndexUnavailable("Индекс выбранной модели пока недоступен. Повторите запрос позже.")
    return str(revision)


async def status() -> dict[str, str]:
    async with engine.connect() as conn:
        row = (await conn.execute(text("SELECT state,detail,space,revision FROM kb_status"))).one()
        if row.state == "ready" and (not row.revision or row.space != cloud.embedding_space()):
            return {"state": "pending", "detail": "Ожидаем подготовку индекса выбранной модели"}
        return {"state": row.state, "detail": row.detail}


async def _progress(state: str, detail: str) -> None:
    log.info("knowledge", state=state, detail=detail)
    async with engine.begin() as conn:
        await conn.execute(
            text("""
            UPDATE kb_status SET state=:state,detail=:detail,updated_at=now()
        """),
            {"state": state, "detail": detail},
        )


async def _loading(done: int, total: int) -> None:
    await _progress("loading", f"Подготовлено материалов ФНС — {done} из {total}")


async def _stage(corpus: list[Prepared]) -> dict[str, str]:
    """Store provenance once. Cache keys depend on exact provider inputs, not download time."""
    payloads: dict[str, str] = {}
    documents = []
    chunks = []
    for page in corpus:
        version = page.version
        doc = page.document
        documents.append(
            {
                "version": version,
                "code": doc.id,
                "metadata": doc.model_dump_json(),
                "snapshot": page.snapshot.model_dump_json() if page.snapshot else None,
            }
        )
        for i, chunk in enumerate(page.chunks):
            content = f"{doc.title}\n{chunk.section}\n{chunk.text}"
            key = digest(content)
            payloads[key] = content
            chunks.append(
                {
                    "source_id": f"{doc.id}:{version[:16]}:{i}",
                    "content_hash": key,
                    "version": version,
                    "section": chunk.section,
                    "excerpt": chunk.text,
                    "curated": chunk.curated,
                }
            )

    async with engine.begin() as conn:
        await conn.execute(
            text("""
            INSERT INTO kb_document(version,code,metadata,snapshot)
            VALUES (:version,:code,cast(:metadata AS jsonb),cast(:snapshot AS jsonb))
            ON CONFLICT (version) DO NOTHING
        """),
            documents,
        )
        await conn.execute(
            text("""
            INSERT INTO kb_chunk(source_id,content_hash,version,section,excerpt,curated)
            VALUES (:source_id,:content_hash,:version,:section,:excerpt,:curated)
            ON CONFLICT (source_id) DO NOTHING
        """),
            chunks,
        )
    return payloads


async def _vectors(payloads: dict[str, str], space: str) -> int:
    async with engine.connect() as conn:
        saved = set(
            await conn.scalars(
                text("""
            SELECT content_hash FROM kb_embedding
            WHERE space=:space AND content_hash=ANY(cast(:hashes AS text[]))
        """),
                {"space": space, "hashes": list(payloads)},
            )
        )
    pending = [key for key in payloads if key not in saved]
    done = len(saved)
    for batch in batched(pending, BATCH_SIZE):
        await _progress("indexing", f"Подготовлено векторов — {done} из {len(payloads)}")
        vectors = await cloud.embed([payloads[key] for key in batch])
        rows = [
            {"space": space, "key": key, "embedding": json.dumps(vector, allow_nan=False)}
            for key, vector in zip(batch, vectors, strict=True)
        ]
        # Short commits allow restart at the last successful batch.
        async with engine.begin() as conn:
            await conn.execute(
                text("""
                INSERT INTO kb_embedding(space,content_hash,embedding)
                VALUES (:space,:key,cast(:embedding AS vector)) ON CONFLICT DO NOTHING
            """),
                rows,
            )
        done += len(batch)
    return len(pending)


async def _activate(corpus: list[Prepared], space: str, inserted: int) -> None:
    versions = sorted(item.version for item in corpus)
    revision = digest(space + "".join(versions))
    count = sum(len(item.chunks) for item in corpus)
    unavailable = sum(item.snapshot is None for item in corpus)
    mode = "имитация" if space.startswith("demo:") else "Cloud.ru"
    detail = f"База готова. Фрагментов — {count}, новых векторов — {inserted} ({mode})."
    if unavailable:
        detail += f" Только краткая справка для {unavailable} из {len(corpus)} материалов."
    async with engine.begin() as conn:
        complete = await conn.scalar(
            text("""
            SELECT count(*) FROM kb_chunk c
            JOIN kb_embedding e ON c.content_hash=e.content_hash AND e.space=:space
            WHERE c.version=ANY(cast(:versions AS text[]))
        """),
            {"versions": versions, "space": space},
        )
        if complete != count:
            raise RuntimeError("Индекс неполон")
        await conn.execute(text("UPDATE kb_document SET active=false WHERE active"))
        await conn.execute(
            text("""
            UPDATE kb_document SET active=true WHERE version=ANY(cast(:versions AS text[]))
        """),
            {"versions": versions},
        )
        await conn.execute(
            text("""
            UPDATE kb_status SET state='ready',detail=:detail,revision=:revision,space=:space,
                updated_at=now()
        """),
            {"detail": detail, "revision": revision, "space": space},
        )
    log.info("knowledge", state="ready", revision=revision, detail=detail)


async def build(root: Path = ROOT, *, offline: bool = False, refresh: bool = False) -> None:
    # A session lock serializes indexers only. It never blocks chat queries or workers.
    async with engine.connect() as lock:
        acquired = await lock.scalar(text("SELECT pg_try_advisory_lock(:id)"), {"id": LOCK_ID})
        await lock.commit()
        if not acquired:
            raise RuntimeError("Индекс уже обновляется")
        try:
            await _progress("loading", "Загружаем и проверяем материалы ФНС")
            corpus = await collect(root, offline=offline, refresh=refresh, progress=_loading)
            space = cloud.embedding_space()
            payloads = await _stage(corpus)
            inserted = await _vectors(payloads, space)
            await _activate(corpus, space, inserted)
        except Exception as exc:
            detail = "Не удалось обновить базу. Проверьте журнал индексации."
            if isinstance(exc, cloud.CloudError):
                detail = f"Не удалось выполнить векторизацию. {exc}"
            await _progress("error", detail)
            log.error("knowledge_failure", error=type(exc).__name__)
            raise
        finally:
            await lock.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})


async def main() -> None:
    configure()
    options = arguments()
    try:
        await build(offline=options.offline, refresh=options.refresh)
    finally:
        await cloud.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
