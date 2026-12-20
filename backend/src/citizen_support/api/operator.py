from typing import Annotated, Literal

from fastapi import APIRouter, Query

from citizen_support.api.auth import OperatorTx, Staff
from citizen_support.api.models import Appeal, Details, Edit, Message, Ok, Page, Reply, Status
from citizen_support.appeals import registry
from citizen_support.conversations.store import history
from citizen_support.core.schemas import Category, Priority, Recipient
from citizen_support.database.db import engine

router = APIRouter(prefix="/operator/appeals")


@router.get("")
async def list_appeals(
    actor: Staff,
    view: Literal["waiting", "active", "all"] = "all",
    sort: Literal["date", "priority"] = "date",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    q: Annotated[str, Query(max_length=150)] = "",
    category: Category | None = None,
    priority: Priority | None = None,
    recipient: Recipient | None = None,
    status: Status | None = None,
    requires_human: bool | None = None,
) -> Page[Appeal]:
    async with engine.connect() as db:
        data, total = await registry.registry(
            db,
            actor.id,
            view,
            sort,
            offset,
            limit,
            q=q,
            category=category,
            priority=priority,
            recipient=recipient,
            status=status,
            requires_human=requires_human,
        )
        return Page(items=[Appeal.model_validate(x) for x in data], total=total)


@router.get("/{aid}")
async def card(
    aid: int,
    actor: Staff,
    before: int | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> Details:
    async with engine.connect() as db:
        item = await registry.get_card(db, aid, actor.id)
        messages, more = await history(db, item.conversation_id, before, limit)
        return Details(
            **dict(item),
            has_operator_reply=await registry.has_reply(db, item.conversation_id, aid),
            messages=[Message.model_validate(r) for r in messages],
            has_more=more,
        )


@router.post("/{aid}/claim")
async def claim(aid: int, cmd: OperatorTx) -> Ok:
    if not cmd.cached:
        await registry.claim(cmd.db, aid, cmd.actor.id, cmd.actor.name or "")
    return Ok()


@router.patch("/{aid}/tasks/{tid}")
async def edit(aid: int, tid: int, data: Edit, cmd: OperatorTx) -> Ok:
    if not cmd.cached:
        await registry.edit(cmd.db, aid, tid, cmd.actor.id, data.model_dump(exclude_unset=True))
    return Ok()


@router.post("/{aid}/messages")
async def reply(aid: int, data: Reply, cmd: OperatorTx) -> Ok:
    if not cmd.cached:
        await registry.send_reply(
            cmd.db, aid, cmd.actor.id, cmd.actor.name or "", data.text, data.source_ids
        )
    return Ok()


@router.post("/{aid}/resolve")
async def resolve(aid: int, cmd: OperatorTx) -> Ok:
    if not cmd.cached:
        await registry.resolve(cmd.db, aid, cmd.actor.id)
    return Ok()
