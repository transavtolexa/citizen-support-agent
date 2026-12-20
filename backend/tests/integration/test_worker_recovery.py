"""Use the isolated PostgreSQL queue and synthetic provider responses only."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from citizen_support.agent.planning import local_plan
from citizen_support.agent.policy import Plan
from citizen_support.conversations.commands import control, receive
from citizen_support.core.config import settings
from citizen_support.core.privacy import REDACTED
from citizen_support.database.queries import one, rows, run, scalar
from citizen_support.integrations import cloud
from citizen_support.workers import runner

pytestmark = pytest.mark.integration


async def submit(database: AsyncEngine, question: str = "Как узнать свой ИНН?") -> RowMapping:
    owner = uuid4().hex
    async with database.begin() as db:
        await run(
            db, "INSERT INTO sessions(id,expires) VALUES (:id,now()+interval '1 day')", id=owner
        )
        cid = await scalar(
            db, "INSERT INTO conversations(owner) VALUES (:id) RETURNING id", id=owner
        )
        await receive(db, cid, owner, question)
    job = await runner.take()
    assert job and job.conversation_id == cid
    return job


async def state(database: AsyncEngine, job: RowMapping) -> tuple[RowMapping, list[RowMapping]]:
    async with database.connect() as db:
        cid = job.conversation_id
        chat = await one(db, "SELECT * FROM conversations WHERE id=:cid", cid=cid)
        total = await scalar(db, "SELECT count(*) FROM appeals WHERE conversation_id=:cid", cid=cid)
        assert chat and total == 1
        messages = await rows(
            db, "SELECT role,text FROM messages WHERE conversation_id=:cid ORDER BY id", cid=cid
        )
        return chat, messages


async def test_context_retains_only_the_current_appeal(
    database: AsyncEngine, knowledge_index: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = await submit(database)
    await runner.execute(job)
    chat, _ = await state(database, job)
    respond = AsyncMock(wraps=runner.respond)
    monkeypatch.setattr(runner, "respond", respond)
    for text in ["Хочу вернуть налог", "Вычет за лечение"]:
        async with database.begin() as db:
            await receive(db, chat.id, chat.owner, text)
        next_job = await runner.take()
        assert next_job
        await runner.execute(next_job)
    first, follow_up = respond.await_args_list
    assert first.args[1] == [] and first.args[2] == []
    assert follow_up.args[1] and follow_up.args[2][0] == "citizen: Хочу вернуть налог"
    assert not any("ИНН" in line for line in follow_up.args[2])


@pytest.mark.parametrize("committed", [False, True])
async def test_disconnect_at_publication_does_not_repeat_generation(
    database: AsyncEngine, knowledge_index: None, monkeypatch: pytest.MonkeyPatch, committed: bool
) -> None:
    job = await submit(database)
    original = runner.event
    attempts = 0

    async def interrupted(db: AsyncConnection, cid: int, kind: str) -> None:
        nonlocal attempts
        await original(db, cid, kind)
        if kind == "message.completed":
            attempts += 1
            if attempts == 1:
                # Exercise rollback of every write, and the ambiguous lost commit acknowledgement.
                if committed:
                    await db.commit()
                else:
                    await db.invalidate()
                raise ConnectionResetError("synthetic disconnect")

    respond = AsyncMock(wraps=runner.respond)
    monkeypatch.setattr(runner, "event", interrupted)
    monkeypatch.setattr(runner, "respond", respond)
    await runner.execute(job)
    respond.assert_awaited_once()
    assert attempts == (1 if committed else 2)
    chat, messages = await state(database, job)
    assert chat.stage is None and [m.role for m in messages] == ["citizen", "agent"]
    assert await runner.take() is None


async def test_database_outage_preserves_job_for_next_worker(
    database: AsyncEngine, knowledge_index: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await submit(database)
    begin = Mock(side_effect=ConnectionRefusedError("private connection detail"))
    with monkeypatch.context() as offline:
        offline.setattr(runner, "engine", SimpleNamespace(begin=begin))
        await runner.execute(first)
    assert begin.call_count == 6  # Three reads, then three attempts to persist the failure.
    chat, messages = await state(database, first)
    assert chat.stage == "analyzing" and [m.role for m in messages] == ["citizen"]
    async with database.begin() as db:
        await run(db, "UPDATE jobs SET lease_until=now() WHERE id=:id", id=first.id)
    recovered = await runner.take()
    assert recovered and recovered.id == first.id and recovered.attempt == 2
    await runner.execute(recovered)
    await runner.execute(first)
    chat, messages = await state(database, first)
    assert chat.stage is None and [m.role for m in messages] == ["citizen", "agent"]


async def test_repeated_worker_crashes_stop_at_attempt_limit(
    database: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = await submit(database)
    async with database.begin() as db:
        await run(db, "UPDATE jobs SET lease_until=now(),attempt=3 WHERE id=:id", id=job.id)
    exhausted = await runner.take()
    assert exhausted and exhausted.attempt == 4
    respond = AsyncMock()
    monkeypatch.setattr(runner, "respond", respond)
    await runner.execute(exhausted)
    respond.assert_not_awaited()
    chat, messages = await state(database, job)
    assert chat.stage == "failed" and [m.role for m in messages] == ["citizen", "system"]
    assert await runner.take() is None


@pytest.mark.parametrize("fault", ["timeout", "wrong_reply", "empty_result"])
async def test_incomplete_processing_can_be_retried_without_duplicate_input(
    database: AsyncEngine, knowledge_index: None, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    job = await submit(database)
    with monkeypatch.context() as mock:
        if fault == "timeout":

            async def stalled(*args: object, **kwargs: object) -> None:
                await asyncio.Event().wait()

            mock.setattr(settings, "job_timeout", 0.3)
            mock.setattr(runner, "respond", AsyncMock(side_effect=stalled))
        else:
            tasks = await runner.respond("Как узнать свой ИНН?", [], [], message_id=job.message_id)
            tasks[0].reply = "unverified"
            mock.setattr(
                runner, "respond", AsyncMock(return_value=tasks if fault == "wrong_reply" else [])
            )
        await runner.execute(job)
    failed, messages = await state(database, job)
    assert failed.stage == "failed" and [m.role for m in messages] == ["citizen", "system"]
    assert "unverified" not in repr(messages)
    async with database.begin() as db:
        await control(db, failed.id, failed.owner, "retry")
    retry = await runner.take()
    assert retry and retry.message_id == job.message_id
    await runner.execute(retry)
    restored, messages = await state(database, job)
    assert restored.appeal_id == failed.appeal_id and restored.stage is None
    assert [m.role for m in messages] == ["citizen", "system", "agent"]


@pytest.mark.parametrize("fault", ["json", "embedding"])
async def test_provider_failure_protects_data_and_keeps_direct_handoff_available(
    database: AsyncEngine,
    knowledge_index: None,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    text = "Где получить регистрационную карту для входа в личный кабинет, почта dummy @ example . invalid"
    job = await submit(database, text)
    content = (
        "private malformed response"
        if fault == "json"
        else Plan(intents=local_plan(text, [])).model_dump_json()
    )
    message = SimpleNamespace(content=content, refusal=None)
    create = AsyncMock(
        return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=None
        )
    )
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    embed = AsyncMock(side_effect=cloud.CloudError("private failure"))
    monkeypatch.setattr(cloud, "_client", lambda operation: client)
    monkeypatch.setattr(cloud, "embed", embed)
    monkeypatch.setattr(settings, "llm_api_key", SecretStr("fake"))
    await runner.execute(job)
    create.assert_awaited_once()
    assert "dummy" not in repr(create.call_args) and REDACTED in repr(create.call_args)
    assert embed.await_count == int(fault == "embedding") and "dummy" not in repr(embed.call_args)
    failed, messages = await state(database, job)
    assert failed.stage == "failed" and not any(m.role == "agent" for m in messages)
    assert "dummy" not in repr(messages) and "private" not in repr(messages)
    async with database.begin() as db:
        await receive(db, failed.id, failed.owner, "Позовите оператора", button=True)
    waiting, messages = await state(database, job)
    assert waiting.status == "waiting" and waiting.appeal_id == failed.appeal_id
    assert messages[-1].role == "system" and await runner.take() is None
    create.assert_awaited_once()
    logs = repr(capsys.readouterr()) + caplog.text
    assert "private" not in logs and "dummy" not in logs
