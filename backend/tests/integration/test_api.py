import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine

from citizen_support.api.main import app
from citizen_support.database.queries import scalar
from citizen_support.workers.runner import execute, take

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def clients(knowledge_index: None) -> AsyncIterator[list[httpx.AsyncClient]]:
    app.state.password = uuid4().hex
    async with AsyncExitStack() as stack:
        sessions = []
        for name in (None, "Анна", "Юлия"):
            client = await stack.enter_async_context(
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://local.test/api/v1/"
                )
            )
            assert (await client.get("session")).status_code == 200
            if name:
                response = await client.post(
                    "operator/login", json={"name": name, "password": app.state.password}
                )
                assert response.status_code == 200
            sessions.append(client)
        yield sessions


async def post(
    client: httpx.AsyncClient, path: str, *, key: str | None = None, **data: object
) -> httpx.Response:
    return await client.post(path, json=data, headers={"Idempotency-Key": key or str(uuid4())})


async def step() -> None:
    job = await take()
    assert job
    await execute(job)


async def test_mixed_appeal_and_exclusive_operator(
    clients: list[httpx.AsyncClient], database: AsyncEngine
) -> None:
    user, a, b = clients
    assert (await user.get("operator/appeals")).status_code == 401
    key = str(uuid4())
    cid = (await post(user, "conversations", key=key)).json()["id"]
    assert (await post(user, "conversations", key=key)).json()["id"] == cid
    path = f"conversations/{cid}/messages"
    assert (await a.get(path)).status_code == 404
    assert (await post(a, path, text="ничего")).status_code == 404
    body = "Как узнать ИНН? Какие документы нужны для вычета? Почему мне не перечислили деньги по заявлению?"
    key = str(uuid4())
    for _ in range(2):
        ack = await post(user, path, key=key, text=body)
        assert ack.status_code == 200, ack.text
    assert (await post(user, path, key=key, text="Другое")).status_code == 409
    current = (await user.get(path)).json()
    assert current["conversation"]["status"] == "waiting"
    aid = current["conversation"]["appeal_id"]
    assert len([x for x in current["items"] if x["role"] == "citizen"]) == 1
    await step()
    data = (await user.get(path)).json()
    assert data["conversation"]["stage"] is None
    assert data["items"][-1]["sources"][0]["url"].startswith("https://service.nalog.ru")
    assert "excerpt" not in data["items"][-1]["sources"][0]
    assert (await post(user, path, text="За обучение, за себя в 2025 году")).status_code == 200
    await step()
    url = f"operator/appeals/{aid}"
    card = (await a.get(url)).json()
    assert [t["decision"] for t in card["tasks"]] == ["ANSWER", "ANSWER", "ESCALATE"]
    assert card["tasks"][2]["draft"]["status"] == "PARTIAL"
    filtered = (
        await a.get(
            f"operator/appeals?view=waiting&category=INN&recipient=REGISTRATION&q={aid}&priority=NORMAL&requires_human=true"
        )
    ).json()
    assert filtered["items"][0]["appeal_id"] == aid
    claims = await asyncio.gather(post(a, url + "/claim"), post(b, url + "/claim"))
    assert sorted(x.status_code for x in claims) == [200, 409]
    owner, other = (a, b) if claims[0].status_code == 200 else (b, a)
    assert (await post(other, url + "/messages", text="чужой ответ")).status_code == 403
    patch = await owner.patch(
        url + "/tasks/1",
        json={
            "category": "ACCOUNT",
            "subcategory": "TECHNICAL",
            "recipient": "TECH_SUPPORT",
            "priority": "HIGH",
            "working_draft": "ИНН 000000000000",
        },
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert patch.status_code == 200, patch.text
    edited = (await owner.get(url)).json()
    assert edited["tasks"][0]["original"]["category"] == "INN" and edited["priority"] == "HIGH"
    assert "000000000000" not in str(edited)
    await post(user, path, text="Снова вопрос про налог")
    async with database.connect() as db:
        assert not await scalar(db, "SELECT count(*) FROM jobs WHERE conversation_id=:id", id=cid)
    assert (
        await post(owner, url + "/messages", text="Готово", source_ids=["foreign"])
    ).status_code == 422
    assert (await post(owner, url + "/messages", text="Готово")).status_code == 200
    assert (await user.get(path)).json()["items"][-1]["text"] == "Готово"
    await post(owner, url + "/resolve")
    assert (await user.get(path)).json()["conversation"]["status"] == "closed"
    assert (await post(user, path, text="Ещё")).status_code == 409


async def test_data_boundaries_and_feedback(clients: list[httpx.AsyncClient]) -> None:
    user, other, op = clients
    cid = (await post(user, "conversations")).json()["id"]
    path = f"conversations/{cid}/messages"
    assert (await post(user, path, text="Привет!")).status_code == 200
    assert (await user.get(path)).json()["conversation"]["appeal_id"] is None
    assert (await post(user, path, text="Как узнать ИНН 012345678901?")).status_code == 200
    await step()
    thread = await user.get(path)
    assert "012345678901" not in thread.text
    data = thread.json()
    assert data["items"][-1]["sources"]
    mid = data["items"][-1]["id"]
    assert (await post(other, f"messages/{mid}/feedback", helpful=True)).status_code == 404
    assert (await post(user, f"messages/{mid}/feedback", helpful=True)).status_code == 200
    assert (await user.get(path + "?limit=1")).json()["items"][0]["helpful"]
    aid = data["conversation"]["appeal_id"]
    assert (await op.get(f"operator/appeals/{aid}")).json()["status"] == "RESOLVED_BY_AGENT"
    await post(user, path, text="Как войти в личный кабинет?")
    await step()
    assert (await user.get(path)).json()["conversation"]["appeal_id"] != aid
    assert (await post(user, f"conversations/{cid}/handoff")).status_code == 200
    assert (await user.get(path)).json()["conversation"]["status"] == "waiting"
    await post(user, f"conversations/{cid}/close")
