"""A bounded pool of workers. Database leases, not process memory, own the jobs."""

import asyncio
import time
from pathlib import Path

import structlog
from opentelemetry import trace
from prometheus_client import Counter, Histogram, start_http_server
from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection

from citizen_support.agent.workflow import compose, respond
from citizen_support.conversations.store import (
    append_message,
    event,
    handoff,
    lock_chat,
    save_tasks,
    tasks_for,
)
from citizen_support.core.config import settings
from citizen_support.core.logging import configure, job_context
from citizen_support.core.schemas import Task
from citizen_support.database.db import engine
from citizen_support.database.queries import one, rows, run, scalar
from citizen_support.integrations.cloud import close, embedding_space
from citizen_support.retrieval.index import active_revision

log = structlog.get_logger(__name__)
processed = Counter("agent_jobs", "Agent messages", ["outcome"])
duration = Histogram("agent_duration_seconds", "Time in worker")
waiting = Histogram("agent_queue_seconds", "Queue time")
tracer = trace.get_tracer(__name__)


class Superseded(Exception):
    """The conversation or lease changed while the worker awaited an external call."""


async def take() -> RowMapping | None:
    async with engine.begin() as db:
        return await one(
            db,
            """UPDATE jobs SET attempt=attempt+1,
            lease_until=clock_timestamp()+make_interval(secs=>:ttl)
            WHERE id=(SELECT id FROM jobs WHERE lease_until IS NULL OR lease_until<clock_timestamp()
            ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
            RETURNING *,EXTRACT(EPOCH FROM clock_timestamp()-created_at) AS wait""",
            ttl=settings.job_timeout + 10,
        )


async def active(db: AsyncConnection, job: RowMapping) -> RowMapping:
    chat = await lock_chat(db, job.conversation_id)
    if (
        chat.generation != job.generation
        or chat.status in ("active", "closed")
        or not await scalar(
            db,
            "SELECT true FROM jobs WHERE id=:id AND attempt=:attempt FOR UPDATE",
            id=job.id,
            attempt=job.attempt,
        )
    ):
        raise Superseded
    return chat


async def process(job: RowMapping) -> None:
    cid, mid = job.conversation_id, job.message_id
    async with engine.begin() as db:
        chat = await active(db, job)
        aid = chat.appeal_id
        body = await scalar(db, "SELECT text FROM messages WHERE id=:mid", mid=mid)
        previous = await tasks_for(db, aid, before=mid)
        dialogue = await rows(
            db,
            """SELECT role,text FROM messages WHERE conversation_id=:cid
            AND id<:mid AND role IN ('citizen','agent') ORDER BY id DESC LIMIT 6""",
            cid=cid,
            mid=mid,
        )

    async def progress(stage: str, items: list[Task]) -> None:
        async with engine.begin() as db:
            await active(db, job)
            if stage == "handoff":
                await handoff(db, cid, aid, items, mid)
            else:
                await run(
                    db, "UPDATE conversations SET stage=:stage WHERE id=:cid", stage=stage, cid=cid
                )
                await event(db, cid, "agent." + stage)

    # Local risk handling and direct handoff have already run in the API transaction.
    # Do not pay for model analysis before the corresponding index can be queried.
    if settings.llm_api_key:
        await active_revision(embedding_space())
    decisions = await respond(
        body,
        previous,
        [f"{r.role}: {r.text}" for r in reversed(dialogue)],
        progress=progress,
        message_id=mid,
    )
    changed = [x for x in decisions if mid in x.message_ids]
    async with engine.begin() as db:
        chat = await active(db, job)
        await save_tasks(db, aid, changed, mid)
        if chat.status != "waiting":
            clarify = any(t.decision == "CLARIFY" for t in decisions)
            await run(
                db,
                "UPDATE appeals SET status=:status WHERE id=:aid",
                status="AWAITING_CLARIFICATION" if clarify else "RESOLVED_BY_AGENT",
                aid=aid,
            )
            await run(
                db,
                "UPDATE conversations SET status=:status WHERE id=:cid",
                status="question" if clarify else "chat",
                cid=cid,
            )
        # The queued system message already explains a standalone handoff.
        visible = [
            x
            for x in changed
            if x.priority != "URGENT" and (len(changed) > 1 or not x.requires_human)
        ]
        body, refs, choices = compose(visible)
        if body:
            await append_message(db, cid, "agent", body, sources=refs, choices=choices)
        await run(db, "UPDATE conversations SET stage=NULL WHERE id=:cid", cid=cid)
        await run(db, "DELETE FROM jobs WHERE id=:id", id=job.id)
        await event(db, cid, "message.completed")


async def fail(job: RowMapping) -> None:
    async with engine.begin() as db:
        chat = await active(db, job)
        await run(db, "DELETE FROM jobs WHERE id=:id", id=job.id)
        await run(db, "UPDATE conversations SET stage='failed' WHERE id=:cid", cid=chat.id)
        if chat.status != "waiting":
            await run(db, "UPDATE appeals SET status='RECEIVED' WHERE id=:aid", aid=chat.appeal_id)
        await append_message(
            db,
            chat.id,
            "system",
            "Не удалось подготовить ответ. Сообщение сохранено. Повторите попытку или позовите оператора.",
        )
        await event(db, chat.id, "message.failed")


async def execute(job: RowMapping) -> None:
    started = time.monotonic()
    waiting.observe(float(job.wait))
    outcome = "completed"
    with (
        tracer.start_as_current_span(
            "agent.process",
            context=job_context(job.trace_id),
            record_exception=False,
            set_status_on_exception=False,
        ) as span,
        structlog.contextvars.bound_contextvars(
            trace_id=trace.format_trace_id(span.get_span_context().trace_id), job=job.id
        ),
    ):
        try:
            try:
                if job.attempt > 3:
                    raise TimeoutError
                async with asyncio.timeout(settings.job_timeout):
                    await process(job)
            except Superseded:
                raise
            except Exception as error:
                outcome = "failed"
                log.error("job_error", kind=type(error).__name__)
                await fail(job)
        except Superseded:
            outcome = "superseded"
        elapsed = time.monotonic() - started
        processed.labels(outcome).inc()
        duration.observe(elapsed)
        log.info(
            "job_finished", outcome=outcome, duration_ms=round(elapsed * 1000), attempt=job.attempt
        )


async def main() -> None:
    configure()
    start_http_server(9100)
    active_jobs: set[asyncio.Task[None]] = set()
    heartbeat = Path("/tmp/citizen-worker-ready")
    try:
        while True:
            try:
                for task in tuple(active_jobs):
                    if task.done():
                        active_jobs.remove(task)
                        task.result()
                if len(active_jobs) >= settings.worker_parallelism:
                    await asyncio.to_thread(heartbeat.touch)
                    await asyncio.wait(active_jobs, timeout=1, return_when=asyncio.FIRST_COMPLETED)
                    continue
                job = await take()
                await asyncio.to_thread(heartbeat.touch)
                if job:
                    active_jobs.add(asyncio.create_task(execute(job)))
                else:
                    await asyncio.sleep(0.12)
            except Exception as exc:
                log.error("worker_unavailable", kind=type(exc).__name__)
                await asyncio.sleep(2)
    finally:
        for task in active_jobs:
            task.cancel()
        await asyncio.gather(*active_jobs, return_exceptions=True)
        await close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
