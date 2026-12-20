from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from citizen_support.conversations.commands import control, receive
from citizen_support.conversations.store import tasks_for
from citizen_support.database.queries import one, run, scalar
from citizen_support.workers.runner import Superseded, execute, process, take

pytestmark = pytest.mark.integration


async def test_atomic_message_and_lease_recovery(database: AsyncEngine) -> None:
    owner = uuid4().hex
    async with database.begin() as db:
        await run(
            db, "INSERT INTO sessions(id,expires) VALUES (:id,now()+interval '1 day')", id=owner
        )
        cid = await scalar(
            db, "INSERT INTO conversations(owner) VALUES (:id) RETURNING id", id=owner
        )
        await receive(db, cid, owner, "Хочу вернуть налог")
    first = await take()
    assert first and first.conversation_id == cid
    assert await take() is None
    async with database.begin() as db:
        await run(db, "UPDATE jobs SET lease_until=now() WHERE id=:id", id=first.id)
    second = await take()
    assert second and second.id == first.id and second.attempt == 2
    with pytest.raises(Superseded):
        await process(first)
    await execute(second)
    async with database.begin() as db:
        chat = await one(db, "SELECT * FROM conversations WHERE id=:id", id=cid)
        assert chat and chat.status == "question" and not chat.stage
        assert (await tasks_for(db, chat.appeal_id))[0].rounds == 1
        await receive(db, cid, owner, "За обучение")
    job = await take()
    assert job
    async with database.begin() as db:
        await control(db, cid, owner, "cancel")
    with pytest.raises(Superseded):
        await process(job)
    async with database.begin() as db:
        await receive(db, cid, owner, "Я вижу чужие документы")
        assert (
            await scalar(db, "SELECT priority FROM appeals WHERE id=:aid", aid=chat.appeal_id)
            == "URGENT"
        )
        assert (
            await scalar(db, "SELECT status FROM conversations WHERE id=:cid", cid=cid) == "waiting"
        )
        await control(db, cid, owner, "close")
