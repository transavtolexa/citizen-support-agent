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
    assert sum(m["text"].count("Нужна индивидуальная проверка") for m in data["items"]) == 1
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


async def test_immediate_claim_and_session_expiry(
    clients: list[httpx.AsyncClient], database: AsyncEngine
) -> None:
    from citizen_support.appeals.registry import release_expired

    user, a, b = clients
    cid = (await post(user, "conversations")).json()["id"]
    path = f"conversations/{cid}/messages"
    message = "Как узнать ИНН? Какие документы нужны для вычета? Почему мне не перечислили деньги по заявлению?"
    assert (await post(user, path, text=message)).status_code == 200
    aid = (await user.get(path)).json()["conversation"]["appeal_id"]
    url = f"operator/appeals/{aid}"
    # Simulate the operator interrupting a worker blocked on its first network request.
    job = await take()
    assert job
    assert (await post(a, url + "/claim")).status_code == 200
    await execute(job)
    details = (await a.get(url)).json()
    assert len(details["tasks"]) == 3
    assert not any(m["role"] == "agent" for m in details["messages"])
    assert (await post(a, "operator/logout")).status_code == 200
    async with database.begin() as db:
        await release_expired(db)
    assert (await post(user, path, text="Ещё вопрос про вычет")).status_code == 200
    assert await take() is None
    assert (await user.get(path)).json()["items"][-1]["role"] == "citizen"
    assert (await b.get(url)).json()["status"] == "WAITING_FOR_OPERATOR"
    assert (await post(b, url + "/claim")).status_code == 200
    assert not (await b.get(url)).json()["has_operator_reply"]
    assert (await post(b, url + "/resolve")).status_code == 409
    assert (await post(b, url + "/messages", text="Спасибо за уточнение.")).status_code == 200
    assert (await b.get(url)).json()["has_operator_reply"]
    assert (await post(b, url + "/resolve")).status_code == 200


async def test_queue_priority_and_fifo(clients: list[httpx.AsyncClient]) -> None:
    user, a, _ = clients
    expected = []
    cids = []
    # A numerical run of six or more digits is intentionally masked as personal data.
    tag = uuid4().hex[:8].translate(str.maketrans("0123456789", "ghijklmnop"))
    for text in (
        "Позовите оператора",
        "Позовите оператора",
        "Вижу чужие документы",
        "Сегодня крайний срок, не могу войти, позовите оператора",
    ):
        cid = (await post(user, "conversations")).json()["id"]
        cids.append(cid)
        path = f"conversations/{cid}/messages"
        assert (await post(user, path, text=f"{text} ({tag})")).status_code == 200
        expected.append((await user.get(path)).json()["conversation"]["appeal_id"])
    queue = (await a.get(f"operator/appeals?view=waiting&q={tag}")).json()["items"]
    assert [r["appeal_id"] for r in queue] == [expected[i] for i in (2, 3, 0, 1)]
    for cid in cids:
        await post(user, f"conversations/{cid}/close")


async def test_bypass_busy_queue_and_cancel_stale_job(
    clients: list[httpx.AsyncClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    from citizen_support.core.config import settings

    user, a, _ = clients
    monkeypatch.setattr(settings, "max_pending", 1)
    first, second = [(await post(user, "conversations")).json()["id"] for _ in range(2)]
    url = f"conversations/{first}"
    other = f"conversations/{second}"
    assert (await post(user, url + "/messages", text="Как узнать ИНН?")).status_code == 200
    assert (
        await post(user, other + "/messages", text="Когда подать декларацию?")
    ).status_code == 429
    assert not (await user.get(other + "/messages")).json()["items"]
    assert (await post(user, other + "/handoff")).status_code == 200
    assert (await post(user, url + "/handoff")).status_code == 200
    assert await take() is None
    first_id = (await user.get(url + "/messages")).json()["conversation"]["appeal_id"]
    assert (await a.get(f"operator/appeals/{first_id}")).json()["tasks"][0]["category"] == "INN"
    for path in (url, other):
        await post(user, path + "/close")


async def test_provider_failure_retry_does_not_duplicate_input(
    clients: list[httpx.AsyncClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    from citizen_support.agent import workflow

    user, *_ = clients
    cid = (await post(user, "conversations")).json()["id"]
    url = f"conversations/{cid}"
    with monkeypatch.context() as mock:

        async def fail(*args: object) -> None:
            raise TimeoutError("private provider response")

        mock.setattr(workflow, "retrieve", fail)
        assert (await post(user, url + "/messages", text="Как узнать ИНН?")).status_code == 200
        await step()
    failed = (await user.get(url + "/messages")).json()
    assert failed["conversation"]["stage"] == "failed" and "private" not in str(failed)
    assert (await post(user, url + "/retry")).status_code == 200
    await step()
    success = (await user.get(url + "/messages")).json()
    assert success["conversation"]["stage"] is None
    assert [m["role"] for m in success["items"]] == ["citizen", "system", "agent"]
    assert success["items"][-1]["sources"]


async def test_index_switch_stops_paid_analysis_and_preserves_failed_request(
    clients: list[httpx.AsyncClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import AsyncMock

    from pydantic import SecretStr

    from citizen_support.core.config import settings
    from citizen_support.workers import runner

    user, operator, _ = clients
    cid = (await post(user, "conversations")).json()["id"]
    url = f"conversations/{cid}"
    model = AsyncMock(side_effect=AssertionError("Model called too early"))
    monkeypatch.setattr(runner, "respond", model)
    monkeypatch.setattr(settings, "llm_api_key", SecretStr("fake"))
    monkeypatch.setattr(settings, "embedding_api_key", SecretStr("fake"))
    text = "Как узнать ИНН? Как открыть личный кабинет?"
    assert (await post(user, url + "/messages", text=text)).status_code == 200
    await step()
    model.assert_not_awaited()
    failed = (await user.get(url + "/messages")).json()["conversation"]
    assert failed["stage"] == "failed"
    assert (await post(user, url + "/handoff")).status_code == 200
    aid = failed["appeal_id"]
    card = (await operator.get(f"operator/appeals/{aid}")).json()
    assert [task["category"] for task in card["tasks"]] == ["INN", "ACCOUNT"]
    await post(user, url + "/close")


async def test_urgent_support_link_is_delivered_once_before_search(
    clients: list[httpx.AsyncClient],
) -> None:
    user, *_ = clients
    cid = (await post(user, "conversations")).json()["id"]
    url = f"conversations/{cid}"
    response = await post(user, url + "/messages", text="Вижу чужие документы. Как узнать ИНН?")
    assert response.status_code == 200
    before = (await user.get(url + "/messages")).json()
    assert before["conversation"]["status"] == "waiting"
    assert before["items"][-1]["sources"][0]["source_id"] == "support-static"
    await step()
    after = (await user.get(url + "/messages")).json()
    assert sum("Не пересылайте" in m["text"] for m in after["items"]) == 1
    assert after["items"][-1]["sources"][0]["url"] == "https://service.nalog.ru/inn.do"
    await post(user, url + "/close")


async def test_repeated_handoffs_acknowledge_each_input_once(
    clients: list[httpx.AsyncClient],
) -> None:
    from citizen_support.agent.policy import REASONS

    user, op, _ = clients
    cid = (await post(user, "conversations")).json()["id"]
    path = f"conversations/{cid}/messages"
    assert (await post(user, path, text="Позовите оператора")).status_code == 200
    thread = (await user.get(path)).json()
    aid = thread["conversation"]["appeal_id"]
    url = f"operator/appeals/{aid}"
    queued_at = (await op.get(url)).json()["queued_at"]
    assert REASONS["operator"] in thread["items"][-1]["text"]
    for text in (
        "Почему не пришли деньги по заявлению?",
        "Почему отказали в вычете? Почему мой платёж не поступил? Как узнать ИНН?",
        "Вижу чужие документы. Как узнать ИНН?",
    ):
        start = len(thread["items"])
        key = str(uuid4())
        for _ in range(2):
            assert (await post(user, path, key=key, text=text)).status_code == 200
        # Acknowledgement must be durable before the worker gets the job.
        early = (await user.get(path)).json()["items"][start:]
        assert early[0]["role"] == "citizen"
        assert f"добавлено к обращению № {aid}" in early[1]["text"]
        await step()
        thread = (await user.get(path)).json()
        assert thread["conversation"]["appeal_id"] == aid
        messages = thread["items"][start:]
        assert len([m for m in messages if m["role"] == "system"]) == 1
        reason = REASONS["incident" if "чужие" in text else "individual"]
        assert sum(m["text"].count(reason) for m in messages) == 1
        if "ИНН" in text:
            assert messages[-1]["sources"][0]["url"] == "https://service.nalog.ru/inn.do"
        if "чужие" in text:
            assert early[-1]["sources"][0]["source_id"] == "support-static"
    card = (await op.get(url)).json()
    assert card["priority"] == "URGENT" and card["queued_at"] == queued_at
    await post(user, f"conversations/{cid}/close")


async def test_new_question_in_queue_can_use_hybrid_search_and_verified_generation(
    clients: list[httpx.AsyncClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from pydantic import SecretStr

    from citizen_support.agent.evidence import Proposals, Verdicts
    from citizen_support.agent.planning import local_plan
    from citizen_support.agent.policy import Plan
    from citizen_support.core.config import settings
    from citizen_support.integrations import cloud

    question = "Куда обратиться за регистрационной картой для входа в личный кабинет ФНС?"
    reply = "За регистрационной картой обратитесь в инспекцию, обслуживающую физических лиц."
    calls = []

    async def generate(system, prompt, schema):
        calls.append(schema)
        if schema is Plan:
            return Plan(intents=local_plan(question, []))
        [item] = json.loads(prompt)
        if schema is Proposals:
            passage, key = next(
                (s, key)
                for s in item["passages"]
                for key, text in s["paragraphs"].items()
                if "регистрационной карты" in text and "инспекциях" in text
            )
            result = {"claims": [{"text": reply, "source_id": passage["source_id"], "quote": key}]}
        else:
            assert schema is Verdicts
            assert "регистрационной карты" in item["claims"][0]["quote"]
            result = {"supported": [True], "applicable": True}
        return schema.model_validate(
            {"answers": [dict(result, task_id=item["task_id"], complete=True, conflict=False)]}
        )

    user, op, _ = clients
    cid = (await post(user, "conversations")).json()["id"]
    path = f"conversations/{cid}/messages"
    await post(user, path, text="Позовите оператора")
    aid = (await user.get(path)).json()["conversation"]["appeal_id"]
    monkeypatch.setattr(settings, "llm_api_key", SecretStr("fake"))
    monkeypatch.setattr(cloud, "generate", generate)
    assert (await post(user, path, text=question)).status_code == 200
    await step()
    thread = (await user.get(path)).json()
    assert calls == [Plan, Proposals, Verdicts]
    assert thread["conversation"]["status"] == "waiting"
    assert thread["conversation"]["appeal_id"] == aid
    message = thread["items"][-1]
    assert message["role"] == "agent" and message["text"] == reply
    assert message["sources"][0]["url"].endswith("/lk-account/")
    card = (await op.get(f"operator/appeals/{aid}")).json()
    assert [task["decision"] for task in card["tasks"]] == ["ESCALATE", "ANSWER"]
    await post(user, f"conversations/{cid}/close")


async def test_worker_handoff_keeps_verifier_diagnostics_in_operator_card(
    clients: list[httpx.AsyncClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    from citizen_support.agent import workflow
    from citizen_support.agent.policy import UNVERIFIED, escalate
    from citizen_support.core.schemas import Source, Task

    diagnostic = "raw verifier diagnostic"

    async def no_evidence(task: Task, demo: bool, guide: str | None = None) -> list[Source]:
        return []

    def legacy_rejection(task: Task, reason: str) -> Task:
        # Simulate the old format with internal details in both fields.
        escalate(task, diagnostic)
        task.reply = diagnostic
        return task

    monkeypatch.setattr(workflow, "retrieve", no_evidence)
    monkeypatch.setattr(workflow, "escalate", legacy_rejection)
    user, op, _ = clients
    cid = (await post(user, "conversations")).json()["id"]
    path = f"conversations/{cid}/messages"
    for text in ("Как узнать ИНН?", "Как войти в личный кабинет? Как подать декларацию?"):
        assert (await post(user, path, text=text)).status_code == 200
        await step()
    thread = (await user.get(path)).json()
    assert diagnostic not in str(thread)
    assert [m["role"] for m in thread["items"]] == ["citizen", "system"] * 2
    assert all(m["text"].count(UNVERIFIED) == 1 for m in thread["items"][1::2])
    aid = thread["conversation"]["appeal_id"]
    card = (await op.get(f"operator/appeals/{aid}")).json()
    assert len(card["tasks"]) == 3
    assert all(t["escalation_reason"] == diagnostic for t in card["tasks"])
    await post(user, f"conversations/{cid}/close")


@pytest.mark.parametrize("configured", ["llm_api_key", "embedding_api_key"])
async def test_partial_configuration_is_not_free_simulation(
    clients: list[httpx.AsyncClient], monkeypatch: pytest.MonkeyPatch, configured: str
) -> None:
    from pydantic import SecretStr

    from citizen_support.core.config import settings

    user, *_ = clients
    assert (await user.get("session")).json()["simulation_only"]
    monkeypatch.setattr(settings, configured, SecretStr("fake"))
    session = (await user.get("session")).json()
    assert session["demo"] and not session["simulation_only"]


async def test_read_cursor_and_event_stream_access(clients, monkeypatch):
    from citizen_support.api import events

    guest, other, _ = clients
    root = "http://local.test"
    monkeypatch.setattr(events, "ready", asyncio.Event())
    assert (await guest.get(root + "/health")).status_code == 503
    for client, route in [(guest, "events"), (other, "operator/events")]:
        res = await client.get(route)
        assert res.status_code == 200 and res.text == "retry: 2000\n\n"
        assert res.headers["cache-control"] == "no-store"
    assert (await guest.get("operator/events")).status_code == 401
    events.ready.set()
    assert (await guest.get(root + "/health")).status_code == 200
    assert "citizen_streams" in (await guest.get(root + "/metrics")).text
    cid = (await post(guest, "conversations")).json()["id"]
    prefix = f"conversations/{cid}"
    assert (await post(guest, prefix + "/messages", text="Как заплатить налоги онлайн?")).is_success
    await step()
    url = prefix + "/messages"
    page = (await guest.get(url)).json()
    assert page["conversation"]["unread"]
    latest = page["items"][-1]["id"]
    assert (await post(other, prefix + "/read", message_id=latest)).status_code == 404
    assert (await post(guest, prefix + "/read", message_id=page["items"][0]["id"])).is_success
    assert (await guest.get(url)).json()["conversation"]["unread"]
    assert (await post(guest, prefix + "/read", message_id=latest)).is_success
    assert not (await guest.get(url)).json()["conversation"]["unread"]
    await post(guest, prefix + "/close")


async def test_concurrent_replay_and_cross_site_write(clients):
    guest, *_ = clients
    key = str(uuid4())
    result = await asyncio.gather(*(post(guest, "conversations", key=key) for _ in range(5)))
    assert all(r.is_success for r in result)
    assert len({r.json()["id"] for r in result}) == 1
    url = f"conversations/{result[0].json()['id']}"
    wrong = await guest.post(
        url + "/messages",
        json={"text": "Сообщение"},
        headers={"Idempotency-Key": str(uuid4()), "Sec-Fetch-Site": "cross-site"},
    )
    assert wrong.status_code == 403
    assert not (await guest.get(url + "/messages")).json()["items"]
    assert (await guest.post(url + "/read", json={})).status_code == 422
