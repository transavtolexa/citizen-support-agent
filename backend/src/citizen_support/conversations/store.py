import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection

from citizen_support.agent.planning import local_plan
from citizen_support.agent.policy import REASONS, escalate, public_reason
from citizen_support.agent.workflow import SUPPORT, assemble
from citizen_support.core.config import settings
from citizen_support.core.schemas import PRIORITIES, Source, Task
from citizen_support.database.queries import one, rows, run, scalar


async def lock_chat(db: AsyncConnection, cid: int, owner: str | None = None) -> RowMapping:
    # READ COMMITTED can return stale columns from the unlocked side of a join
    # after waiting for another claimant. Acquire the lock before projecting the appeal.
    await run(db, "SELECT id FROM conversations WHERE id=:cid FOR UPDATE", cid=cid)
    chat = await one(
        db,
        """SELECT c.*, a.status appeal_status, a.assigned
        FROM conversations c LEFT JOIN appeals a ON a.id=c.appeal_id
        WHERE c.id=:cid""",
        cid=cid,
    )
    if not chat or owner is not None and chat.owner != owner:
        raise HTTPException(404, "Диалог не найден.")
    return chat


async def event(db: AsyncConnection, cid: int, kind: str) -> None:
    row = await one(
        db,
        """WITH ev AS (
        INSERT INTO events (conversation_id,appeal_id,kind)
        SELECT id,appeal_id,:kind FROM conversations WHERE id=:cid RETURNING id,appeal_id)
        SELECT ev.*, c.owner FROM ev JOIN conversations c ON c.id=:cid""",
        cid=cid,
        kind=kind,
    )
    assert row
    data = json.dumps(dict(row) | {"type": kind, "conversation_id": cid})
    await run(db, "SELECT pg_notify('citizen_events', :data)", data=data)


async def append_message(
    db: AsyncConnection,
    cid: int,
    role: str,
    body: str,
    *,
    author: str | None = None,
    sources: list[Source] | None = None,
    choices: list[str] | None = None,
) -> int:
    if role == "agent" and settings.demo:
        author = "Налоговый помощник · демо"
    mid = int(
        await scalar(
            db,
            """INSERT INTO messages
        (conversation_id,appeal_id,role,text,author,sources,choices)
        SELECT id,appeal_id,:role,:body,:author,CAST(:sources AS jsonb),CAST(:choices AS jsonb)
        FROM conversations WHERE id=:cid RETURNING id""",
            cid=cid,
            role=role,
            body=body,
            author=author,
            sources=json.dumps([s.model_dump() for s in sources or []]),
            choices=json.dumps(choices or []),
        )
    )
    await run(
        db,
        """UPDATE conversations SET updated_at=clock_timestamp(),last_message=:mid,
            unread=:unread WHERE id=:cid""",
        mid=mid,
        unread=role != "citizen",
        cid=cid,
    )
    return mid


async def history(
    db: AsyncConnection, cid: int, before: int | None, limit: int
) -> tuple[list[RowMapping], bool]:
    result = await rows(
        db,
        """SELECT * FROM messages WHERE conversation_id=:cid
        AND id<:before ORDER BY id DESC LIMIT :limit""",
        cid=cid,
        before=before or 2**63 - 1,
        limit=limit + 1,
    )
    return result[:limit][::-1], len(result) > limit


async def invalidate(db: AsyncConnection, cid: int) -> None:
    await run(
        db, "UPDATE conversations SET generation=generation+1,stage=NULL WHERE id=:cid", cid=cid
    )
    await run(db, "DELETE FROM jobs WHERE conversation_id=:cid", cid=cid)


async def tasks_for(db: AsyncConnection, aid: int, *, before: int | None = None) -> list[Task]:
    if before is None:
        raw = await rows(
            db, "SELECT analysis FROM tasks WHERE appeal_id=:aid ORDER BY task_id", aid=aid
        )
    else:
        raw = await rows(
            db,
            """SELECT DISTINCT ON (task_id) agent_result AS analysis FROM revisions
            WHERE appeal_id=:aid AND message_id<:before AND agent_result IS NOT NULL
            ORDER BY task_id,id DESC""",
            aid=aid,
            before=before,
        )
    return [Task.model_validate(r.analysis) for r in raw]


async def save_tasks(db: AsyncConnection, aid: int, tasks: list[Task], mid: int) -> None:
    if not tasks:
        return
    for task in tasks:
        data = {"aid": aid, "tid": task.task_id, "value": task.model_dump_json(), "mid": mid}
        await run(
            db,
            """WITH changed AS (
           INSERT INTO tasks(appeal_id,task_id,analysis) VALUES (:aid,:tid,CAST(:value AS jsonb))
           ON CONFLICT(appeal_id,task_id) DO UPDATE SET analysis=excluded.analysis
           WHERE tasks.analysis IS DISTINCT FROM excluded.analysis RETURNING *)
           INSERT INTO revisions(appeal_id,task_id,message_id,agent_result)
           SELECT appeal_id,task_id,:mid,analysis FROM changed""",
            **data,
        )
    await summarize(db, aid)


async def summarize(db: AsyncConnection, aid: int) -> None:
    items = await rows(
        db,
        "SELECT analysis || corrections AS data FROM tasks WHERE appeal_id=:aid ORDER BY task_id",
        aid=aid,
    )
    if not items:
        return
    top: dict[str, Any] = max(
        (row.data for row in items), key=lambda d: PRIORITIES.index(d["priority"])
    )
    await run(
        db,
        """UPDATE appeals SET priority=:priority,priority_reason=:reason,
             requires_human=requires_human OR :human WHERE id=:aid""",
        aid=aid,
        priority=top["priority"],
        reason=top["priority_reason"],
        human=any(row.data["requires_human"] for row in items),
    )


def _handoff_reason(reply: str, priority: str) -> str:
    # Older tasks can contain a verifier diagnostic in reply as well as escalation_reason.
    if priority == "URGENT":
        return REASONS["incident"]
    return public_reason(reply)


async def handoff(db: AsyncConnection, cid: int, aid: int, decisions: list[Task], mid: int) -> None:
    # The API and worker can both escalate the same input, including after a retry.
    # The conversation lock serializes revisions and public notices in one transaction.
    previous = await rows(
        db,
        """SELECT DISTINCT agent_result->>'reply' AS reply, agent_result->>'priority' AS priority
        FROM revisions WHERE appeal_id=:aid AND message_id=:mid
        AND agent_result->>'requires_human'='true'""",
        aid=aid,
        mid=mid,
    )
    announced = {_handoff_reason(row.reply, row.priority) for row in previous}
    reasons = dict.fromkeys(
        _handoff_reason(t.reply, t.priority) for t in decisions if t.requires_human
    )
    await save_tasks(db, aid, decisions, mid)
    fresh = await scalar(
        db,
        """UPDATE appeals SET status='WAITING_FOR_OPERATOR',requires_human=true,
        queued_at=clock_timestamp() WHERE id=:aid AND status NOT IN ('WAITING_FOR_OPERATOR','IN_PROGRESS')
        RETURNING id""",
        aid=aid,
    )
    incident = REASONS["incident"]
    notice = [reason for reason in reasons if reason != incident and reason not in announced]
    if fresh:
        await run(db, "UPDATE conversations SET status='waiting' WHERE id=:cid", cid=cid)
        notice.append(f"Обращение № {aid} в учебном сервисе ожидает оператора.")
    elif reasons and not announced:
        notice.append(
            f"Сообщение добавлено к обращению № {aid}. Оно по-прежнему ожидает оператора."
        )
    if notice:
        await append_message(db, cid, "system", " ".join(notice))
    if incident in reasons and incident not in announced:
        await append_message(db, cid, "agent", incident, sources=[SUPPORT])
    await event(db, cid, "operator.requested" if fresh else "appeal.updated")


async def preserve_pending(db: AsyncConnection, cid: int) -> None:
    """Finish the card even when a claim supersedes an unprocessed composite message."""
    pending = await one(
        db,
        """SELECT m.id,m.appeal_id,m.text FROM conversations c
        LEFT JOIN jobs j ON j.conversation_id=c.id
        JOIN messages m ON m.id=coalesce(j.message_id, CASE WHEN c.stage='failed' THEN (
            SELECT max(id) FROM messages WHERE conversation_id=c.id
            AND appeal_id=c.appeal_id AND role='citizen'
        ) END) WHERE c.id=:cid""",
        cid=cid,
    )
    if not pending or pending.appeal_id is None:
        return
    aid, mid = pending.appeal_id, pending.id
    previous = await tasks_for(db, aid, before=mid)
    recorded = {t.task_id for t in await tasks_for(db, aid) if mid in t.message_ids}
    intents = local_plan(pending.text, previous)
    additional = []
    for task in assemble(intents, previous, mid):
        if mid in task.message_ids and task.task_id not in recorded:
            if not task.reply:
                escalate(
                    task,
                    "Подготовка ответа прервана до проверки источников. Вопрос передан специалисту.",
                )
            additional.append(task)
    await save_tasks(db, aid, additional, mid)
