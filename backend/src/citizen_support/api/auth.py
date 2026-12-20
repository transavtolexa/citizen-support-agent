import asyncio
import hashlib
import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncConnection

from citizen_support.api.models import Login, Session
from citizen_support.core.config import settings
from citizen_support.database.db import engine
from citizen_support.database.queries import one, run
from citizen_support.retrieval.index import status

router = APIRouter()
GUEST = "citizen_guest"
STAFF = "citizen_staff"


def password_file() -> str:
    path = settings.operator_file
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x") as output:
            path.chmod(0o600)
            output.write(secrets.token_urlsafe(24) + "\n")
    except FileExistsError:
        pass
    value = path.read_text().strip()
    if not value:
        raise RuntimeError("Empty operator password")
    return value


@dataclass(frozen=True)
class Actor:
    id: str
    name: str | None
    lifetime: float


async def identity(request: Request, cookie: str) -> Actor | None:
    token = request.cookies.get(cookie)
    if not token:
        return None
    async with engine.connect() as db:
        row = await one(
            db,
            """SELECT id,name,extract(epoch from expires-now()) AS remaining
            FROM sessions WHERE id=:key AND expires>now() AND (name IS NOT NULL)=:op""",
            key=hashlib.sha256(token.encode()).hexdigest(),
            op=cookie == STAFF,
        )
        return Actor(row.id, row.name, float(row.remaining)) if row else None


async def guest(request: Request) -> Actor:
    actor = await identity(request, GUEST)
    if not actor:
        raise HTTPException(401, "Гостевая сессия истекла. Обновите страницу.")
    return actor


async def staff(request: Request) -> Actor:
    actor = await identity(request, STAFF)
    if not actor:
        raise HTTPException(401, "Войдите в кабинет оператора.")
    return actor


async def issue(response: Response, name: str | None = None) -> None:
    token = secrets.token_urlsafe(32)
    ttl = 12 * 3600 if name else 30 * 86400
    async with engine.begin() as db:
        await run(
            db,
            """INSERT INTO sessions(id,name,expires)
            VALUES(:key,:name,now()+make_interval(secs=>:ttl))""",
            key=hashlib.sha256(token.encode()).hexdigest(),
            name=name,
            ttl=ttl,
        )
    response.set_cookie(
        STAFF if name else GUEST,
        token,
        httponly=True,
        secure=settings.secure_cookie,
        samesite="strict",
        max_age=ttl,
        path="/api/v1",
    )


async def session_info(name: str | None) -> Session:
    return Session(
        operator=name,
        demo=settings.demo,
        simulation_only=not (settings.llm_api_key or settings.embedding_api_key),
        knowledge=await status(),
    )


@router.get("/session")
async def session(request: Request, response: Response) -> Session:
    if not await identity(request, GUEST):
        await issue(response)
    operator = await identity(request, STAFF)
    return await session_info(operator.name if operator else None)


@router.post("/operator/login")
async def login(data: Login, response: Response, request: Request) -> Session:
    if not secrets.compare_digest(data.password.encode(), request.app.state.password.encode()):
        await asyncio.sleep(0.4)
        raise HTTPException(401, "Неверный пароль оператора.")
    if await identity(request, STAFF):
        raise HTTPException(409, "Сначала выйдите из кабинета.")
    await issue(response, data.name)
    return await session_info(data.name)


@router.post("/operator/logout")
async def logout(response: Response, actor: Annotated[Actor, Depends(staff)]) -> Session:
    async with engine.begin() as db:
        await run(db, "UPDATE sessions SET expires=now() WHERE id=:key", key=actor.id)
        await run(
            db, "SELECT pg_notify('citizen_events', :data)", data=json.dumps({"logout": actor.id})
        )
    response.delete_cookie(STAFF, path="/api/v1")
    return await session_info(None)


@dataclass
class Command:
    db: AsyncConnection
    actor: Actor
    cached: bool
    result: dict[str, Any] = field(default_factory=lambda: {"ok": True})


@asynccontextmanager
async def transaction(request: Request, key: UUID, actor: Actor) -> AsyncIterator[Command]:
    signature = hashlib.sha256(request.url.path.encode() + await request.body()).hexdigest()
    async with engine.begin() as db:
        # Serialize only commands sent by this session, avoiding duplicate first submissions.
        limit = await one(
            db,
            """UPDATE sessions SET
            requests=CASE WHEN window_start<now()-interval '1 minute' THEN 1 ELSE requests+1 END,
            window_start=CASE WHEN window_start<now()-interval '1 minute' THEN now() ELSE window_start END
            WHERE id=:actor AND expires>now() RETURNING requests""",
            actor=actor.id,
        )
        if not limit:
            raise HTTPException(401, "Сессия истекла.")
        prior = await one(
            db,
            "SELECT signature,result FROM commands WHERE session_id=:actor AND key=:key",
            actor=actor.id,
            key=key,
        )
        if prior:
            if signature != prior.signature:
                raise HTTPException(409, "Идентификатор команды уже использован.")
            yield Command(db, actor, True, prior.result)
            return
        if limit.requests > (300 if actor.name else 90) and request.url.path.endswith(
            ("/messages", "/conversations")
        ):
            raise HTTPException(429, "Слишком много сообщений. Повторите через минуту.")
        cmd = Command(db, actor, False)
        yield cmd
        await run(
            db,
            """INSERT INTO commands(session_id,key,signature,result)
            VALUES(:actor,:key,:signature,CAST(:result AS jsonb))""",
            actor=actor.id,
            key=key,
            signature=signature,
            result=json.dumps(cmd.result),
        )


Guest = Annotated[Actor, Depends(guest)]
Staff = Annotated[Actor, Depends(staff)]

Key = Annotated[UUID, Header(alias="Idempotency-Key")]


async def citizen_command(request: Request, key: Key, actor: Guest) -> AsyncIterator[Command]:
    async with transaction(request, key, actor) as cmd:
        yield cmd


async def operator_command(request: Request, key: Key, actor: Staff) -> AsyncIterator[Command]:
    async with transaction(request, key, actor) as cmd:
        yield cmd


Tx = Annotated[Command, Depends(citizen_command, scope="function")]
OperatorTx = Annotated[Command, Depends(operator_command, scope="function")]
