"""One LISTEN connection per API process. Slow subscribers must re-read authoritative state."""

import asyncio
import json
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Any

import structlog
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from prometheus_client import Gauge

from citizen_support.api.auth import Actor, Guest, Staff
from citizen_support.appeals.registry import release_expired
from citizen_support.database.db import engine

router = APIRouter()
connections = Gauge("citizen_streams", "Connected clients")
log = structlog.get_logger(__name__)
_subscribers: dict[str, set[asyncio.Queue[str | None]]] = defaultdict(set)
ready = asyncio.Event()


def publish(channel: str, packet: str | None) -> None:
    for queue in _subscribers.get(channel, ()):
        if queue.full():
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait(None)
        else:
            queue.put_nowait(packet)


def notify(conn: Any, pid: int, channel: str, payload: str) -> None:
    item = json.loads(payload)
    if "logout" in item:
        publish("staff", None)
        return
    owner = item.pop("owner")
    seq = item.pop("id")

    def format_event() -> str:
        return f"id: {seq}\ndata: {json.dumps(item)}\n\n"

    if item["type"] != "appeal.updated":
        publish(owner, format_event())
    if item["appeal_id"] and not item["type"].startswith("agent."):
        item["type"] = "appeal.updated"
        publish("staff", format_event())


async def listen() -> None:
    while True:
        try:
            async with engine.connect() as db:
                conn = (await db.get_raw_connection()).driver_connection
                assert conn is not None
                await conn.add_listener("citizen_events", notify)
                try:
                    ready.set()
                    while True:
                        async with db.begin():
                            await release_expired(db)
                        await asyncio.sleep(5)
                finally:
                    if not conn.is_closed():
                        await conn.remove_listener("citizen_events", notify)
        except Exception as error:
            log.error("listener_unavailable", kind=type(error).__name__)
        finally:
            ready.clear()
            for group in _subscribers:
                publish(group, None)
        await asyncio.sleep(2)


async def stream(actor: Actor) -> AsyncIterator[str]:
    channel = "staff" if actor.name else actor.id
    queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=64)
    _subscribers[channel].add(queue)
    deadline = time.monotonic() + actor.lifetime
    connections.inc()
    try:
        yield "retry: 2000\n\n"
        while ready.is_set() and (left := deadline - time.monotonic()) > 0:
            try:
                packet = await asyncio.wait_for(queue.get(), min(left, 15))
                if packet is None:
                    return
                yield packet
            except TimeoutError:
                yield ": heartbeat\n\n"
    finally:
        _subscribers[channel].discard(queue)
        if not _subscribers[channel]:
            del _subscribers[channel]
        connections.dec()


def subscribe(actor: Actor) -> StreamingResponse:
    return StreamingResponse(
        stream(actor),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )


@router.get("/events")
async def updates(actor: Guest) -> StreamingResponse:
    return subscribe(actor)


@router.get("/operator/events")
async def operator_updates(actor: Staff) -> StreamingResponse:
    return subscribe(actor)
