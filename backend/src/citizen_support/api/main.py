import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from uuid import uuid4

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry import trace
from prometheus_client import CONTENT_TYPE_LATEST, Gauge, Histogram, generate_latest

from citizen_support.api import auth, citizen, events, operator
from citizen_support.core.logging import configure
from citizen_support.database.db import engine
from citizen_support.database.queries import scalar

log = structlog.get_logger(__name__)
latency = Histogram("citizen_http_seconds", "HTTP time to response headers", ["route", "status"])
queue = Gauge("citizen_jobs", "Pending and leased jobs")
tracer = trace.get_tracer(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure()
    app.state.password = await asyncio.to_thread(auth.password_file)
    listener = asyncio.create_task(events.listen())
    try:
        yield
    finally:
        listener.cancel()
        with suppress(asyncio.CancelledError):
            await listener
        await engine.dispose()


app = FastAPI(title="Налоговый помощник", version="1.0", lifespan=lifespan)
for module in (auth, citizen, operator, events):
    app.include_router(module.router, prefix="/api/v1")


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
    return JSONResponse({"detail": "Проверьте поля и длину сообщения."}, 422)


@app.middleware("http")
async def observe(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    if (
        request.method in ("POST", "PATCH")
        and request.headers.get("sec-fetch-site") == "cross-site"
    ):
        return JSONResponse({"detail": "Недопустимый источник запроса."}, 403)
    started = time.monotonic()
    request_id = uuid4().hex
    with (
        tracer.start_as_current_span(
            "http.request", record_exception=False, set_status_on_exception=False
        ) as span,
        structlog.contextvars.bound_contextvars(
            request_id=request_id,
            trace_id=trace.format_trace_id(span.get_span_context().trace_id),
            span_id=trace.format_span_id(span.get_span_context().span_id),
        ),
    ):
        try:
            response = await call_next(request)
        except Exception as exc:
            log.error("request_failed", kind=type(exc).__name__)
            return JSONResponse({"detail": "Сервис временно недоступен. Повторите попытку."}, 503)
        duration = time.monotonic() - started
        route = getattr(request.scope.get("route"), "path", "unknown")
        span.update_name(route)
        latency.labels(route, response.status_code).observe(duration)
        if request.method != "GET" or response.status_code >= 400:
            log.info(
                "request",
                route=route,
                status=response.status_code,
                elapsed_ms=round(duration * 1000),
            )
        response.headers["X-Request-ID"] = request_id
        response.headers["Cache-Control"] = "no-store"
        return response


@app.get("/health", include_in_schema=False)
async def health() -> Response:
    async with engine.connect() as db:
        await scalar(db, "SELECT 1 FROM alembic_version")
    return JSONResponse({"listener": events.ready.is_set()}, 200 if events.ready.is_set() else 503)


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    async with engine.connect() as db:
        queue.set(await scalar(db, "SELECT count(*) FROM jobs"))
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
