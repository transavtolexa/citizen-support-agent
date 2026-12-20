"""Exercise the installed SDK against in-memory HTTP responses, without network access."""

import json
import socket
from contextlib import asynccontextmanager

import httpx2
import pytest
from openai import AsyncOpenAI
from pydantic import SecretStr

from citizen_support.agent.evidence import Proposals
from citizen_support.core.config import settings
from citizen_support.integrations import cloud


async def test_sdk_cloud_contracts(monkeypatch):
    def reject_network(*args, **kwargs):
        pytest.fail("The SDK test must never open a network connection")

    @asynccontextmanager
    async def quota():
        yield

    requests = []
    answer = Proposals.model_validate(
        {"answers": [{"task_id": 1, "claims": [], "complete": False, "conflict": False}]}
    )
    vectors = [[0.25] * 1024, [0.75] * 1024]

    async def handle(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        requests.append((request.method, request.url.path, request.headers["authorization"], body))
        if request.url.path == "/v1/embeddings":
            payload = {
                "object": "list",
                "model": body["model"],
                "data": [
                    {"object": "embedding", "embedding": vectors[i], "index": i} for i in (1, 0)
                ],
                "usage": {"prompt_tokens": 6, "total_tokens": 6},
            }
        else:
            payload = {
                "id": "chatcmpl-fixture",
                "object": "chat.completion",
                "created": 1,
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": answer.model_dump_json()},
                    }
                ],
                "usage": {"prompt_tokens": 7, "completion_tokens": 4, "total_tokens": 11},
            }
        return httpx2.Response(200, json=payload)

    def sdk(**kwargs):
        transport = httpx2.MockTransport(handle)
        client = httpx2.AsyncClient(transport=transport, trust_env=False)
        return AsyncOpenAI(http_client=client, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", reject_network)
    monkeypatch.setattr(socket.socket, "connect", reject_network)
    monkeypatch.setattr(cloud, "quota", quota)
    monkeypatch.setattr(cloud, "AsyncOpenAI", sdk)
    monkeypatch.setattr(cloud, "_clients", {})
    monkeypatch.setattr(settings, "cloud_base_url", "https://cloud.invalid/v1")
    monkeypatch.setattr(settings, "llm_api_key", SecretStr("fake-llm"))
    monkeypatch.setattr(settings, "embedding_api_key", SecretStr("fake-embedding"))
    monkeypatch.setattr(settings, "llm_model", "openai/gpt-oss-120b")
    alternate = "GigaChat/GigaChat-4-37B-A3"
    texts = ["Вопрос", "Ответ"]
    try:
        with cloud.measure_usage() as usage:
            assert await cloud.generate("Задача", "Вопрос", Proposals) == answer
            assert await cloud.embed(texts) == vectors
            assert await cloud.generate("Задача", "Вопрос", Proposals, model=alternate) == answer
    finally:
        await cloud.close()

    assert usage == cloud.Usage(
        metered_calls=3,
        llm_calls=2,
        embedding_calls=1,
        input_tokens=14,
        output_tokens=8,
        embedding_tokens=6,
    )
    default, embedding, other = requests
    assert default[:3] == other[:3] == ("POST", "/v1/chat/completions", "Bearer fake-llm")
    assert embedding[:3] == ("POST", "/v1/embeddings", "Bearer fake-embedding")
    assert embedding[3] == {
        "input": texts,
        "model": settings.embedding_model,
        "encoding_format": "float",
    }
    for body, model in ((default[3], settings.llm_model), (other[3], alternate)):
        assert body["model"] == model
        assert body["messages"] == [
            {"role": "system", "content": "Задача"},
            {"role": "user", "content": "Вопрос"},
        ]
        assert body["response_format"] == {
            "type": "json_schema",
            "json_schema": {
                "name": "Proposals",
                "schema": Proposals.model_json_schema(),
                "strict": True,
            },
        }
    assert default[3]["reasoning_effort"] == "low"
    assert "reasoning_effort" not in other[3]
