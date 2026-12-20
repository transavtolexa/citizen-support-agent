"""Operator projections and ownership rules. Every mutation locks the conversation first."""

import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection

from citizen_support.conversations.store import (
    append_message,
    event,
    invalidate,
    lock_chat,
    preserve_pending,
    summarize,
)
from citizen_support.core.privacy import mask
from citizen_support.core.schemas import Source
from citizen_support.database.queries import one, rows, run, scalar

_PROJECTION = """SELECT a.*, a.id AS appeal_id, s.name AS operator, coalesce(a.assigned=:actor,false) AS mine,
    COALESCE((SELECT jsonb_agg(t.analysis || jsonb_build_object(
        'working_draft',NULL,'original',CASE WHEN t.corrections='{}' THEN NULL ELSE t.analysis END
    ) || t.corrections ORDER BY t.task_id) FROM tasks t WHERE t.appeal_id=a.id),'[]') AS tasks
    FROM appeals a LEFT JOIN sessions s ON a.assigned=s.id """
_PRIORITY = "CASE a.priority WHEN 'URGENT' THEN 0 WHEN 'HIGH' THEN 1 ELSE 2 END"


async def get_card(db: AsyncConnection, aid: int, actor: str) -> RowMapping:
    item = await one(db, _PROJECTION + "WHERE a.id=:aid", aid=aid, actor=actor)
    if not item:
        raise HTTPException(404, "Обращение не найдено.")
    return item


async def registry(
    db: AsyncConnection, actor: str, view: str, sort: str, offset: int, limit: int, **filters: Any
) -> tuple[list[RowMapping], int]:
    clauses = []
    args = {}
    if view == "waiting":
        clauses.append("a.status='WAITING_FOR_OPERATOR'")
    elif view == "active":
        clauses.append("a.status='IN_PROGRESS'")
    if q := filters.get("q", "").strip().lstrip("№").strip():
        clauses.append("(a.id::text=:q OR strpos(lower(a.summary),lower(:q))>0)")
        args["q"] = q if q.isdecimal() else mask(q)
    for field in ("status", "priority", "requires_human"):
        if (value := filters.get(field)) is not None:
            clauses.append(f"a.{field}=:{field}")
            args[field] = value
    task_filters = []
    for field in ("category", "recipient"):
        if value := filters.get(field):
            task_filters.append(f"((t.analysis || t.corrections)->>'{field}')=:{field}")
            args[field] = value
    if task_filters:
        clauses.append(
            "EXISTS (SELECT 1 FROM tasks t WHERE t.appeal_id=a.id AND "
            + " AND ".join(task_filters)
            + ")"
        )
    condition = " WHERE " + " AND ".join(clauses) if clauses else ""
    order = "a.created_at DESC,a.id DESC"
    if view == "waiting":
        order = _PRIORITY + ",a.queued_at,a.id"
    elif sort == "priority":
        order = _PRIORITY + "," + order
    total = await scalar(db, "SELECT count(*) FROM appeals a" + condition, **args)
    result = await rows(
        db,
        _PROJECTION + condition + " ORDER BY " + order + " LIMIT :limit OFFSET :offset",
        **args,
        actor=actor,
        limit=limit,
        offset=offset,
    )
    return result, total


async def owned(db: AsyncConnection, aid: int, actor: str, *, claim: bool = False) -> int:
    cid = await scalar(db, "SELECT conversation_id FROM appeals WHERE id=:aid", aid=aid)
    if cid is None:
        raise HTTPException(404, "Обращение не найдено.")
    chat = await lock_chat(db, cid)
    if chat.appeal_id != aid or chat.status == "closed":
        raise HTTPException(409, "Это обращение уже завершено.")
    if claim:
        if chat.appeal_status != "WAITING_FOR_OPERATOR":
            raise HTTPException(409, "Обращение уже взято в работу или снято с очереди.")
    elif chat.assigned != actor or chat.appeal_status != "IN_PROGRESS":
        raise HTTPException(403, "Писать и вносить изменения может только назначенный оператор.")
    return int(cid)


async def claim(db: AsyncConnection, aid: int, actor: str, name: str) -> None:
    cid = await owned(db, aid, actor, claim=True)
    changed = await scalar(
        db,
        """UPDATE appeals SET assigned=:actor,status='IN_PROGRESS'
        WHERE id=:aid AND status='WAITING_FOR_OPERATOR' AND assigned IS NULL RETURNING id""",
        actor=actor,
        aid=aid,
    )
    if not changed:
        raise HTTPException(409, "Другой оператор уже принял обращение.")
    await preserve_pending(db, cid)
    await invalidate(db, cid)
    await run(db, "UPDATE conversations SET status='active',human_only=true WHERE id=:cid", cid=cid)
    await append_message(db, cid, "system", f"К диалогу подключился оператор — {name}.")
    await event(db, cid, "operator.connected")


async def release_expired(db: AsyncConnection) -> None:
    # Return orphaned claims to the human queue without restarting an agent job.
    items = await rows(
        db,
        """SELECT c.id,c.appeal_id FROM conversations c JOIN appeals a ON a.id=c.appeal_id
        JOIN sessions s ON s.id=a.assigned WHERE a.status='IN_PROGRESS' AND s.expires<=now()
        LIMIT 100 FOR UPDATE OF c SKIP LOCKED""",
    )
    for chat in items:
        await run(
            db,
            """UPDATE appeals SET assigned=NULL,status='WAITING_FOR_OPERATOR'
            WHERE id=:aid""",
            aid=chat.appeal_id,
        )
        await run(db, "UPDATE conversations SET status='waiting' WHERE id=:cid", cid=chat.id)
        await append_message(
            db, chat.id, "system", "Сеанс оператора завершился. Диалог снова в очереди."
        )
        await event(db, chat.id, "operator.requested")


async def edit(
    db: AsyncConnection, aid: int, tid: int, actor: str, changes: dict[str, Any]
) -> None:
    cid = await owned(db, aid, actor)
    task = await scalar(
        db,
        "SELECT analysis || corrections FROM tasks WHERE appeal_id=:aid AND task_id=:tid",
        aid=aid,
        tid=tid,
    )
    if task is None:
        raise HTTPException(404, "Задача не найдена.")
    if not changes or any(
        v is None and k not in ("recipient", "working_draft") for k, v in changes.items()
    ):
        raise HTTPException(422, "Заполните поля задачи.")
    for key in ("working_draft", "subcategory"):
        if changes.get(key):
            changes[key] = mask(changes[key])
    if changes.get("priority", task["priority"]) != task["priority"]:
        changes["priority_reason"] = "Приоритет изменён оператором. Прежнее решение сохранено."
    updated = task | changes
    if (updated["category"] == "OUT_OF_SCOPE") != (updated["recipient"] is None):
        raise HTTPException(422, "Проверьте соответствие адресата и категории.")
    await run(
        db,
        """WITH edited AS (
       UPDATE tasks SET corrections=corrections || CAST(:changes AS jsonb)
       WHERE appeal_id=:aid AND task_id=:tid RETURNING appeal_id,task_id)
       INSERT INTO revisions(appeal_id,task_id,operator_id,changes)
       SELECT appeal_id,task_id,:actor,CAST(:changes AS jsonb) FROM edited""",
        changes=json.dumps(changes),
        aid=aid,
        tid=tid,
        actor=actor,
    )
    await summarize(db, aid)
    await event(db, cid, "appeal.updated")


async def send_reply(
    db: AsyncConnection, aid: int, actor: str, name: str, body: str, source_ids: list[str]
) -> None:
    cid = await owned(db, aid, actor)
    card = await get_card(db, aid, actor)
    available = {
        s["source_id"]: Source.model_validate(s) for t in card.tasks for s in t["draft"]["sources"]
    }
    if not set(source_ids) <= available.keys():
        raise HTTPException(422, "Выберите источник из карточки обращения.")
    safe = mask(body)
    if not safe:
        raise HTTPException(422, "Введите текст ответа.")
    await append_message(
        db,
        cid,
        "operator",
        safe,
        author=name,
        sources=[available[key] for key in dict.fromkeys(source_ids)],
    )
    await event(db, cid, "operator.message")


async def has_reply(db: AsyncConnection, cid: int, aid: int) -> bool:
    return bool(
        await scalar(
            db,
            """SELECT EXISTS(SELECT 1 FROM messages WHERE conversation_id=:cid
           AND appeal_id=:aid AND role='operator')""",
            cid=cid,
            aid=aid,
        )
    )


async def resolve(db: AsyncConnection, aid: int, actor: str) -> None:
    cid = await owned(db, aid, actor)
    if not await has_reply(db, cid, aid):
        raise HTTPException(409, "Сначала отправьте ответ гражданину.")
    await run(db, "UPDATE appeals SET status='RESOLVED_BY_OPERATOR' WHERE id=:aid", aid=aid)
    await run(db, "UPDATE conversations SET status='closed' WHERE id=:cid", cid=cid)
    await append_message(db, cid, "system", "Оператор завершил обращение. Диалог закрыт.")
    await event(db, cid, "conversation.closed")
