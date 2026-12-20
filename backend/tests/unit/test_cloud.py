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
