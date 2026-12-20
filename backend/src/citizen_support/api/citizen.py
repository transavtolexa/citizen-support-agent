from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from citizen_support.api.auth import Guest, Tx
from citizen_support.api.models import (
    Conversation,
    Feedback,
    History,
    Message,
    Ok,
    Page,
    Read,
    Submission,
)
from citizen_support.conversations.commands import control, receive
from citizen_support.conversations.store import event, history, lock_chat
from citizen_support.core.privacy import mask
from citizen_support.database.db import engine
from citizen_support.database.queries import one, rows, run, scalar

router = APIRouter()
_SELECT = """SELECT c.*,s.name AS operator FROM conversations c
LEFT JOIN appeals a ON a.id=c.appeal_id LEFT JOIN sessions s ON s.id=a.assigned """


@router.post("/conversations")
async def create(cmd: Tx) -> Conversation:
    if not cmd.cached:
        row = await one(
            cmd.db,
            "INSERT INTO conversations(owner) VALUES (:actor) RETURNING *, NULL AS operator",
            actor=cmd.actor.id,
        )
        cmd.result = Conversation.model_validate(row).model_dump(mode="json")
    return Conversation.model_validate(cmd.result)


@router.get("/conversations")
async def conversations(
    actor: Guest,
    q: Annotated[str, Query(max_length=150)] = "",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> Page[Conversation]:
    async with engine.connect() as db:
        condition = " WHERE c.owner=:owner AND strpos(lower(c.title),lower(:q))>0 "
        args = {"owner": actor.id, "q": mask(q)}
        total = await scalar(db, "SELECT count(*) FROM conversations c" + condition, **args)
        items = await rows(
            db,
            _SELECT
            + condition
            + "ORDER BY c.updated_at DESC,c.id DESC LIMIT :limit OFFSET :offset",
            **args,
            limit=limit,
            offset=offset,
        )
        return Page(items=[Conversation.model_validate(x) for x in items], total=total)


@router.get("/conversations/{cid}/messages")
async def thread(
    cid: int,
    actor: Guest,
    before: int | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> History:
    async with engine.connect() as db:
        chat = await one(
            db, _SELECT + "WHERE c.id=:cid AND c.owner=:actor", cid=cid, actor=actor.id
        )
        if not chat:
            raise HTTPException(404, "Диалог не найден.")
        items, more = await history(db, cid, before, limit)
        return History(
            conversation=Conversation.model_validate(chat),
            items=[Message.model_validate(r) for r in items],
            has_more=more,
        )


@router.post("/conversations/{cid}/messages")
async def send(cid: int, data: Submission, cmd: Tx) -> Ok:
    if not cmd.cached:
        await receive(cmd.db, cid, cmd.actor.id, data.text)
    return Ok()


@router.post("/conversations/{cid}/read")
async def read(cid: int, data: Read, cmd: Tx) -> Ok:
    if not cmd.cached:
        await lock_chat(cmd.db, cid, cmd.actor.id)
        await run(
            cmd.db,
            "UPDATE conversations SET unread=false WHERE id=:cid AND last_message=:mid",
            cid=cid,
            mid=data.message_id,
        )
    return Ok()


@router.post("/conversations/{cid}/handoff")
async def call_operator(cid: int, cmd: Tx) -> Ok:
    if not cmd.cached:
        await receive(cmd.db, cid, cmd.actor.id, "Позовите оператора", button=True)
    return Ok()


@router.post("/conversations/{cid}/cancel")
async def cancel(cid: int, cmd: Tx) -> Ok:
    if not cmd.cached:
        await control(cmd.db, cid, cmd.actor.id, "cancel")
    return Ok()


@router.post("/conversations/{cid}/retry")
async def retry(cid: int, cmd: Tx) -> Ok:
    if not cmd.cached:
        await control(cmd.db, cid, cmd.actor.id, "retry")
    return Ok()


@router.post("/conversations/{cid}/close")
async def close(cid: int, cmd: Tx) -> Ok:
    if not cmd.cached:
        await control(cmd.db, cid, cmd.actor.id, "close")
    return Ok()


@router.post("/messages/{mid}/feedback")
async def feedback(mid: int, data: Feedback, cmd: Tx) -> Ok:
    if not cmd.cached:
        cid = await scalar(
            cmd.db,
            """UPDATE messages m SET helpful=:helpful,feedback_reason=:reason
            FROM conversations c WHERE m.id=:mid AND m.conversation_id=c.id AND c.owner=:actor
            AND m.role IN ('agent','operator') RETURNING c.id""",
            actor=cmd.actor.id,
            mid=mid,
            helpful=data.helpful,
            reason=mask(data.reason),
        )
        if not cid:
            raise HTTPException(404, "Ответ не найден.")
        await event(cmd.db, cid, "feedback.updated")
    return Ok()
