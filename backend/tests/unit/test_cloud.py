from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import BaseModel, ConfigDict, SecretStr

from citizen_support.core.config import settings
from citizen_support.integrations import cloud


@pytest.fixture
def apis(monkeypatch):
    @asynccontextmanager
    async def quota():
        yield

    chat = AsyncMock()
    embedding = AsyncMock()
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=chat)),
        embeddings=SimpleNamespace(create=embedding),
    )
    monkeypatch.setattr(cloud, "quota", quota)
    monkeypatch.setattr(cloud, "_client", lambda op: client)
    monkeypatch.setattr(settings, "embedding_api_key", SecretStr("fake"))
    return chat, embedding


class Example(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool


async def test_two_independent_clients_no_shared_credentials(monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", SecretStr("fake-llm"))
    monkeypatch.setattr(settings, "embedding_api_key", SecretStr("fake-vector"))
    assert cloud._client("llm").api_key == "fake-llm"
    assert cloud._client("embedding").api_key == "fake-vector"
    await cloud.close()


async def test_no_keys_mock_vectors_do_not_enter_production_space(monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", SecretStr(""))
    monkeypatch.setattr(settings, "embedding_api_key", SecretStr(""))
    with pytest.raises(cloud.CloudError):
        await cloud.generate("s", "p", Example)
    a, b = await cloud.embed(["инн", "ИНН"])
    assert a == b and len(a) == 1024 and sum(a) == 1
    assert cloud.embedding_space().startswith("demo:")


async def test_batch_index_order_is_checked_and_usage_scoped(apis):
    _, embedding = apis

    def row(index):
        return SimpleNamespace(index=index, embedding=[float(index + 1)] * 1024)

    embedding.return_value = SimpleNamespace(
        data=[row(1), row(0)], usage=SimpleNamespace(prompt_tokens=5)
    )
    with cloud.measure_usage() as usage:
        a, b = await cloud.embed(["one", "two"])
    assert (
        a[0] == 1
        and b[0] == 2
        and usage.embedding_calls == usage.metered_calls == 1
        and usage.embedding_tokens == 5
    )
    for invalid in [
        [row(1), row(1)],
        [row(1)],
        [row(0), SimpleNamespace(index=1, embedding=[1.0])],
    ]:
        embedding.return_value.data = invalid
        with pytest.raises(cloud.CloudError):
            await cloud.embed(["one", "two"])
    assert usage.embedding_calls == usage.metered_calls == 1


async def test_llm_schema_usage_and_redacted_failures(apis):
    chat, _ = apis
    msg = SimpleNamespace(content='{"ok":true}', refusal=None)
    chat.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=msg, finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=3),
    )
    with cloud.measure_usage() as usage:
        parsed = await cloud.generate("instruction", "question", Example)
        assert (
            usage.llm_calls == usage.metered_calls == 1
            and usage.input_tokens == 10
            and usage.output_tokens == 3
        )
    assert parsed.ok
    assert (
        chat.call_args.kwargs["response_format"]["json_schema"]["schema"]
        == Example.model_json_schema()
    )
    for payload in ['{"ok": "yes"}', "private"]:
        msg.content = payload
        with pytest.raises(cloud.CloudError) as caught:
            await cloud.generate(
                "instruction", "question", Example, model="GigaChat/GigaChat-4-37B-A3"
            )
        assert payload not in str(caught.value)


async def test_limited_retries_and_breaker(apis, monkeypatch):
    chat, _ = apis
    monkeypatch.setattr(cloud, "_breakers", {"llm": cloud.Breaker()})
    monkeypatch.setattr(cloud.asyncio, "sleep", AsyncMock())
    chat.side_effect = TimeoutError()
    for _ in range(3):
        with pytest.raises(cloud.CloudError):
            await cloud.generate("instruction", "question", Example)
    assert chat.await_count == 5


@pytest.mark.parametrize(("http", "attempts"), [(429, 3), (503, 3), (401, 1)])
async def test_provider_http_failures_are_bounded_and_redacted(apis, monkeypatch, http, attempts):
    import httpx2
    from openai import APIStatusError

    chat, _ = apis
    monkeypatch.setattr(cloud, "_breakers", {"llm": cloud.Breaker()})
    monkeypatch.setattr(cloud.asyncio, "sleep", AsyncMock())
    request = httpx2.Request("POST", "https://example.invalid/mock")
    response = httpx2.Response(http, request=request)
    chat.side_effect = APIStatusError("sensitive_body", response=response, body=None)
    with cloud.measure_usage() as usage, pytest.raises(cloud.CloudError) as err:
        await cloud.generate("internal", "synthetic", Example)
    assert chat.await_count == usage.llm_calls == attempts
    assert usage.metered_calls == 0 and "sensitive_body" not in str(err.value)


async def test_budgeted_failure_remains_reserved_and_never_retries(apis, monkeypatch, tmp_path):
    import sqlite3
    from contextlib import closing

    chat, _ = apis
    path = tmp_path / "ledger"
    monkeypatch.setattr(settings, "cloud_ledger_file", path)
    monkeypatch.setattr(cloud, "_breakers", {"llm": cloud.Breaker()})
    chat.side_effect = TimeoutError()
    with pytest.raises(cloud.CloudError):
        await cloud.generate("internal", "synthetic", Example)
    assert chat.await_count == 1 and chat.call_args.kwargs["max_tokens"] == 4096
    with closing(sqlite3.connect(path)) as db:
        amount, cost = db.execute("SELECT reserved,actual FROM charges").fetchone()
        assert amount > 0 and cost is None


@pytest.mark.parametrize(("retry", "attempts"), [("2", 3), ("1000", 1), ("invalid", 1)])
async def test_rate_limit_respects_retry_after(apis, monkeypatch, retry, attempts):
    import httpx2
    from openai import APIStatusError

    chat, _ = apis
    monkeypatch.setattr(cloud, "_breakers", {"llm": cloud.Breaker()})
    delay = AsyncMock()
    monkeypatch.setattr(cloud.asyncio, "sleep", delay)
    request = httpx2.Request("POST", "https://example.invalid/mock")
    response = httpx2.Response(429, request=request, headers={"Retry-After": retry})
    chat.side_effect = APIStatusError("do not expose", response=response, body=None)
    with pytest.raises(cloud.CloudError):
        await cloud.generate("internal", "synthetic", Example)
    assert chat.await_count == attempts and delay.await_count == attempts - 1
    assert all(call.args[0] >= 2 for call in delay.await_args_list)


@pytest.mark.parametrize("repeat_length", [True, False])
async def test_recover_only_from_confirmed_truncation(apis, monkeypatch, tmp_path, repeat_length):
    from citizen_support.integrations import budget

    chat, _ = apis
    path = tmp_path / "ledger"
    monkeypatch.setattr(settings, "cloud_ledger_file", path)

    def response(reason, body):
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason=reason, message=SimpleNamespace(content=body, refusal=None)
                )
            ],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=17, total_tokens=125),
        )

    broken = response("length", "partial material")
    chat.side_effect = [broken, broken if repeat_length else response("stop", '{"ok":true}')]
    with cloud.measure_usage() as usage:
        if repeat_length:
            with pytest.raises(cloud.CloudError):
                await cloud.generate("internal", "question", Example)
        else:
            assert (await cloud.generate("internal", "question", Example)).ok
    assert chat.await_count == usage.metered_calls == usage.llm_calls == 2
    assert usage.output_tokens == 50
    assert budget.held(path) == (budget.RATES["prompt"] * 200 + budget.RATES["completion"] * 50)
    assert [a.kwargs["reasoning_effort"] for a in chat.await_args_list] == ["low", "low"]
    assert chat.await_args_list[0].kwargs["messages"] != chat.await_args_list[1].kwargs["messages"]
    assert "partial material" not in str(chat.await_args_list[1])
