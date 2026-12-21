"""Cloud.ru clients share one PostgreSQL concurrency limit across all processes."""

import asyncio
import hashlib
import math
import random
import re
import sqlite3
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

import structlog
from openai import APIConnectionError, APIStatusError, AsyncOpenAI, OpenAIError, omit
from opentelemetry import trace
from prometheus_client import Counter, Histogram
from pydantic import BaseModel
from sqlalchemy import text

from citizen_support.core.config import settings
from citizen_support.database.db import engine
from citizen_support.integrations import budget

type Operation = Literal["embedding", "llm"]
DIMENSIONS = 1024
log = structlog.get_logger(__name__)
tracer = trace.get_tracer(__name__)
latency = Histogram("cloud_request_seconds", "Provider call duration", ["operation", "outcome"])
tokens = Counter("cloud_tokens", "Tokens reported by provider", ["kind"])
_clients: dict[Operation, AsyncOpenAI] = {}


class CloudError(RuntimeError):
    """Safe provider error. Never exposes prompts, API responses or credentials."""


class _Truncated(CloudError):
    """The provider confirmed usage and explicitly reported the output limit."""


@dataclass
class Usage:
    metered_calls: int = 0
    llm_calls: int = 0
    embedding_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    embedding_tokens: int = 0


_usage: ContextVar[Usage | None] = ContextVar("usage", default=None)


@contextmanager
def measure_usage() -> Iterator[Usage]:
    usage = Usage()
    token = _usage.set(usage)
    try:
        yield usage
    finally:
        _usage.reset(token)


def _track(kind: str, amount: int) -> None:
    usage = _usage.get()
    if usage is not None:
        setattr(usage, kind, getattr(usage, kind) + amount)
    if kind.endswith("_tokens"):
        tokens.labels(kind).inc(amount)


def _client(operation: Operation) -> AsyncOpenAI:
    if operation not in _clients:
        key = settings.llm_api_key if operation == "llm" else settings.embedding_api_key
        if not key:
            raise CloudError("Для выбранной операции нет ключа")
        _clients[operation] = AsyncOpenAI(
            api_key=key.get_secret_value(),
            base_url=settings.cloud_base_url,
            timeout=settings.cloud_timeout,
            max_retries=0,
        )
    return _clients[operation]


async def close() -> None:
    while _clients:
        _, client = _clients.popitem()
        await client.close()


@asynccontextmanager
async def quota() -> AsyncIterator[None]:
    """Acquire a short transaction lease. Do not retain a pool connection during IO."""
    owner = uuid4()
    deadline = time.monotonic() + min(settings.cloud_timeout, 10)
    while True:
        async with engine.begin() as conn:
            slot = await conn.scalar(
                text("""
                UPDATE cloud_slots SET owner=:owner,
                    expires=clock_timestamp()+make_interval(secs=>:ttl)
                WHERE slot=(
                    SELECT slot FROM cloud_slots WHERE slot<=:capacity AND expires<=clock_timestamp()
                    ORDER BY expires LIMIT 1 FOR UPDATE SKIP LOCKED
                ) RETURNING slot
            """),
                {
                    "owner": owner,
                    "ttl": settings.cloud_timeout + 5,
                    "capacity": settings.cloud_parallelism,
                },
            )
        if slot is not None:
            break
        if time.monotonic() >= deadline:
            raise CloudError("Лимит параллельных вызовов исчерпан")
        await asyncio.sleep(random.uniform(0.06, 0.16))
    try:
        yield
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("""
                UPDATE cloud_slots SET owner=NULL, expires='-infinity'
                WHERE slot=:slot AND owner=:owner
            """),
                {"slot": slot, "owner": owner},
            )


@dataclass
class Breaker:
    failures: int = 0
    retry_at: float = 0.0

    def failure(self) -> None:
        self.failures += 1
        if self.failures >= 5:
            self.retry_at = time.monotonic() + 15


_breakers: dict[Operation, Breaker] = {"llm": Breaker(), "embedding": Breaker()}


async def _call[T](operation: Operation, model: str, action: Callable[[], Awaitable[T]]) -> T:
    breaker = _breakers[operation]
    attempts = 1 if settings.cloud_ledger_file else 3
    for attempt in range(attempts):
        wait_seconds = 0.0
        if breaker.retry_at > time.monotonic():
            raise CloudError("Провайдер временно недоступен")
        async with quota():
            start = time.monotonic()
            outcome = "error"
            _track(operation + "_calls", 1)
            try:
                # The SDK exception may contain citizen text, so never record its payload.
                with tracer.start_as_current_span(
                    f"cloud.{operation}", record_exception=False, set_status_on_exception=False
                ):
                    async with asyncio.timeout(settings.cloud_timeout):
                        result = await action()
                breaker.failures = 0
                breaker.retry_at = 0
                outcome = "ok"
                return result
            except (budget.BudgetError, sqlite3.Error) as exc:
                outcome = "budget"
                raise CloudError("Облачный вызов остановлен контролем затрат") from exc
            except _Truncated:
                outcome = "length"
                raise
            except APIStatusError as exc:
                outcome = str(exc.status_code)
                if exc.status_code == 429:
                    retry = exc.response.headers.get("retry-after", "").strip()
                    if retry:
                        # Do not retry early when the requested delay exceeds our deadline,
                        # or when the provider sent an unsupported date rather than seconds.
                        if (
                            not re.fullmatch(r"[0-9]{1,6}", retry)
                            or int(retry) > settings.cloud_timeout
                        ):
                            raise CloudError("Повтор отложен провайдером") from None
                        wait_seconds = float(retry)
                if exc.status_code not in (408, 429) and exc.status_code < 500:
                    raise CloudError(f"Cloud.ru HTTP {outcome}") from None
            except (TimeoutError, APIConnectionError):
                outcome = "timeout_or_network"
            except (ValueError, TypeError, AttributeError, IndexError, OpenAIError):
                outcome = "invalid_response"
                raise CloudError("Нарушен формат ответа Cloud.ru") from None
            finally:
                elapsed = time.monotonic() - start
                latency.labels(operation, outcome).observe(elapsed)
                log.info(
                    "cloud_request",
                    operation=operation,
                    model=model,
                    attempt=attempt + 1,
                    outcome=outcome,
                    elapsed_ms=round(elapsed * 1000),
                )
        breaker.failure()
        if attempt + 1 < attempts:
            await asyncio.sleep(max(wait_seconds, random.uniform(0.15, 0.35) * (2**attempt)))
    raise CloudError("Исчерпаны попытки запроса в Cloud.ru")


@asynccontextmanager
async def _meter(model: str, count: int = 1) -> AsyncIterator[Usage]:
    path = settings.cloud_ledger_file
    ticket = await asyncio.to_thread(budget.reserve, path, model, count) if path else None
    start = time.monotonic()
    usage = Usage()
    try:
        yield usage
    finally:
        if path and ticket and usage.metered_calls:
            await asyncio.to_thread(
                budget.settle,
                path,
                ticket,
                usage.input_tokens + usage.embedding_tokens,
                usage.output_tokens,
                round((time.monotonic() - start) * 1000),
            )


async def generate[T: BaseModel](
    system: str, prompt: str, schema: type[T], *, model: str | None = None
) -> T:
    client = _client("llm")
    selected = model or settings.llm_model
    concise = False

    async def request() -> T:
        async with _meter(selected) as record:
            response = await client.chat.completions.create(
                model=selected,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema.__name__,
                        "schema": schema.model_json_schema(),
                        "strict": True,
                    },
                },
                reasoning_effort=("minimal" if concise else "low")
                if selected == budget.GPT
                else omit,
                max_tokens=budget.MAX_OUTPUT,
                temperature=0,
            )
            if response.usage:
                record.metered_calls = 1
                record.input_tokens = response.usage.prompt_tokens
                record.output_tokens = max(
                    response.usage.completion_tokens,
                    (getattr(response.usage, "total_tokens", None) or 0) - record.input_tokens,
                )
        if response.usage:
            _track("metered_calls", 1)
            _track("input_tokens", record.input_tokens)
            _track("output_tokens", record.output_tokens)
        choice = response.choices[0]
        if (
            choice.finish_reason == "length"
            and response.usage
            and record.input_tokens > 0
            and not choice.message.refusal
            and selected == budget.GPT
        ):
            raise _Truncated("Превышен лимит генерации")
        if choice.finish_reason != "stop" or not choice.message.content or choice.message.refusal:
            log.warning(
                "completion_unavailable",
                schema=schema.__name__,
                truncated=choice.finish_reason == "length",
            )
            raise ValueError("Incomplete completion")
        return schema.model_validate_json(choice.message.content, strict=True)

    try:
        return await _call("llm", selected, request)
    except _Truncated:
        # A partial JSON document must never enter a prompt or reach an end user.
        # A fresh call acquires its own quota slot and budget reservation.
        concise = True
        system += "\nВерни компактный JSON без повторов. Сохрани все задачи и условия."
        return await _call("llm", selected, request)


def embedding_space() -> str:
    """Demo and real embeddings must never share storage or query cache entries."""
    if not settings.embedding_api_key:
        return "demo:word-hash:v1:1024"
    return f"{settings.cloud_base_url}:{settings.embedding_model}:float:{DIMENSIONS}:v1"


def _simulated_vector(value: str) -> list[float]:
    # Only for exercising SQL and ranking without paid API access. No semantic model.
    vector = [0.0] * DIMENSIONS
    for term in re.findall(r"\w+", value.lower()) or ["-"]:
        bucket = int.from_bytes(hashlib.blake2s(term.encode(), digest_size=4).digest()) % DIMENSIONS
        vector[bucket] += 1
    return vector


async def embed(inputs: list[str]) -> list[list[float]]:
    if not inputs:
        return []
    if not settings.embedding_api_key:
        return [_simulated_vector(value) for value in inputs]
    client = _client("embedding")

    async def request() -> list[list[float]]:
        async with _meter(settings.embedding_model, len(inputs)) as record:
            result = await client.embeddings.create(
                input=inputs, model=settings.embedding_model, encoding_format="float"
            )
            if result.usage:
                record.metered_calls = 1
                record.embedding_tokens = max(
                    result.usage.prompt_tokens, getattr(result.usage, "total_tokens", None) or 0
                )
        if result.usage:
            _track("metered_calls", 1)
            _track("embedding_tokens", record.embedding_tokens)
        rows = sorted(result.data, key=lambda row: row.index)
        if [row.index for row in rows] != list(range(len(inputs))):
            raise ValueError("Missing or repeated embedding")
        for row in rows:
            if (
                len(row.embedding) != DIMENSIONS
                or not any(row.embedding)
                or not all(math.isfinite(x) for x in row.embedding)
            ):
                raise ValueError("Invalid vector")
        return [row.embedding for row in rows]

    return await _call("embedding", settings.embedding_model, request)
