from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from citizen_support.conversations.commands import receive
from citizen_support.conversations.store import tasks_for
from citizen_support.core.config import settings
from citizen_support.database.queries import rows, run, scalar
from citizen_support.workers.runner import process, take

pytestmark = pytest.mark.integration


async def create_chat(database: AsyncEngine) -> tuple[int, str]:
    owner = uuid4().hex
    async with database.begin() as db:
        await run(
            db, "INSERT INTO sessions(id,expires) VALUES (:id,now()+interval '1 day')", id=owner
        )
        cid = await scalar(
            db, "INSERT INTO conversations(owner) VALUES (:id) RETURNING id", id=owner
        )
    return cid, owner


async def ask(database: AsyncEngine, cid: int, owner: str, message: str) -> int:
    async with database.begin() as db:
        await receive(db, cid, owner, message)
        aid = await scalar(db, "SELECT appeal_id FROM conversations WHERE id=:id", id=cid)
    job = await take()
    assert job and job.conversation_id == cid
    await process(job)
    return int(aid)


@pytest.mark.parametrize(
    ("text", "button", "priority"),
    [
        ("Позвать оператора", False, "NORMAL"),
        ("Позовите оператора", True, "NORMAL"),
        ("В кабинете декларация, которую я не подавал", False, "URGENT"),
    ],
)
async def test_immediate_handoff_with_no_provider(
    database: AsyncEngine, monkeypatch: pytest.MonkeyPatch, text: str, button: bool, priority: str
) -> None:
    monkeypatch.setattr(settings, "llm_api_key", SecretStr("invalid"))
    cid, owner = await create_chat(database)
    async with database.begin() as db:
        await receive(db, cid, owner, text, button=button)
        await receive(db, cid, owner, "Позовите оператора", button=True)
        assert not await scalar(db, "SELECT count(*) FROM jobs WHERE conversation_id=:id", id=cid)
        [appeal] = await rows(
            db, "SELECT status,priority FROM appeals WHERE conversation_id=:id", id=cid
        )
        assert (appeal.status, appeal.priority) == ("WAITING_FOR_OPERATOR", priority)


async def test_topic_change_and_context_after_resolution(
    database: AsyncEngine, knowledge_index: None
) -> None:
    cid, owner = await create_chat(database)
    education = await ask(database, cid, owner, "Как получить вычет за своё обучение за 2025 год?")
    inn = await ask(database, cid, owner, "А как узнать свой ИНН?")
    assert inn != education
    async with database.begin() as db:
        appeals = await rows(
            db, "SELECT id,status FROM appeals WHERE conversation_id=:id ORDER BY id", id=cid
        )
        assert [(a.id, a.status) for a in appeals] == [
            (education, "RESOLVED_BY_AGENT"),
            (inn, "RESOLVED_BY_AGENT"),
        ]
        [first] = await tasks_for(db, education)
        [second] = await tasks_for(db, inn)
        assert (first.year, second.year, second.category) == (2025, None, "INN")
        assert not set(first.message_ids).intersection(second.message_ids)


async def test_real_followup_preserves_year_and_appeal(
    database: AsyncEngine, knowledge_index: None
) -> None:
    cid, owner = await create_chat(database)
    aid = await ask(database, cid, owner, "Как получить вычет за своё обучение за 2025 год?")
    assert await ask(database, cid, owner, "А если я оплатил учёбу ребёнка?") == aid
    async with database.begin() as db:
        [task] = await tasks_for(db, aid)
        assert task.year == 2025 and len(task.message_ids) == 2
    new = await ask(database, cid, owner, "А как подать декларацию?")
    assert new != aid


async def test_independent_task_while_waiting(database: AsyncEngine, knowledge_index: None) -> None:
    cid, owner = await create_chat(database)
    async with database.begin() as db:
        await receive(db, cid, owner, "Позвать оператора")
    aid = await ask(database, cid, owner, "А как узнать свой ИНН?")
    async with database.begin() as db:
        [appeal] = await rows(db, "SELECT id,status FROM appeals WHERE conversation_id=:id", id=cid)
        assert (appeal.id, appeal.status) == (aid, "WAITING_FOR_OPERATOR")
        assert [x.decision for x in await tasks_for(db, aid)] == ["ESCALATE", "ANSWER"]


async def test_negated_request_and_genuine_clarification(
    database: AsyncEngine, knowledge_index: None
) -> None:
    cid, owner = await create_chat(database)
    first = await ask(database, cid, owner, "Не нужен оператор, как узнать ИНН?")
    second = await ask(
        database, cid, owner, "Никогда не оформлял вычет за обучение, с чего начать?"
    )
    assert second != first
    async with database.begin() as db:
        [inn] = await tasks_for(db, first)
        [deduction] = await tasks_for(db, second)
        assert (inn.decision, deduction.decision) == ("ANSWER", "CLARIFY")
    assert await ask(database, cid, owner, "За себя в 2025 году") == second
    async with database.begin() as db:
        [task] = await tasks_for(db, second)
        assert task.decision == "ANSWER" and task.rounds == 1
