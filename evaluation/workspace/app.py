"""Opt-in FastAPI service on a separate, private volume, with no public registration."""

import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import Field

from citizen_support.database.db import engine
from citizen_support.integrations import cloud

from . import exchange, paid, participant, runs, store, usability


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    store.initialize()
    try:
        yield
    finally:
        await paid.shutdown()
        await cloud.close()
        await engine.dispose()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
api = APIRouter(prefix=store.PREFIX)


@app.middleware("http")
async def protect(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    if request.method == "POST" and (
        request.headers.get("x-research") != "1"
        or request.headers.get("sec-fetch-site", "same-origin") not in {"same-origin", "none"}
    ):
        return JSONResponse({"detail": "Запрос отклонён"}, 403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(RequestValidationError)
@app.exception_handler(ValueError)
async def validation_error(_: Request, error: Exception) -> Response:
    # Never echo passwords, reference answers or imported records.
    return JSONResponse({"detail": "Проверьте поля и формат переданных данных"}, 422)


@app.exception_handler(OSError)
@app.exception_handler(sqlite3.Error)
async def state_error(_: Request, error: Exception) -> Response:
    return JSONResponse({"detail": "Проверьте состояние и доступность файлов эксперимента"}, 409)


class Login(runs.Input):
    password: str = Field(min_length=1, max_length=256)


def session_view(user: store.Identity | None) -> dict[str, Any]:
    return dict(
        name=user.name if user else None,
        run=(user.run or None) if user else None,
        role=user.role if user else None,
    )


@api.get("/health")
def health() -> dict[str, bool]:
    with store.connection() as db:
        db.execute("SELECT 1 FROM runs LIMIT 1")
    return {"ok": True}


@api.get("/session")
def session(request: Request) -> dict[str, Any]:
    return session_view(store.signed_in(request))


@api.post("/login")
def login(body: Login, response: Response) -> dict[str, Any]:
    return session_view(store.login(response, body.password))


@api.post("/logout")
def logout(request: Request, response: Response) -> dict[str, bool]:
    store.logout(request, response)
    return {"ok": True}


api.include_router(runs.router)
api.include_router(participant.router)
api.include_router(exchange.router)
api.include_router(usability.router)
api.include_router(paid.router)
app.include_router(api)
