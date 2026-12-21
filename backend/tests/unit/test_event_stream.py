"""Resubscribe after overflow and enforce the ownership boundary for updates."""

import asyncio
import json

from citizen_support.api import events
from citizen_support.api.auth import Actor


async def test_overflow_closes_only_the_affected_stream(monkeypatch):
    gate = asyncio.Event()
    gate.set()
    monkeypatch.setattr(events, "ready", gate)
    a = events.stream(Actor("alice", None, 20))
    b = events.stream(Actor("bob", None, 20))
    try:
        assert await anext(a) == await anext(b) == "retry: 2000\n\n"
        for i in range(65):
            events.notify(
                None,
                1,
                "citizen_events",
                json.dumps(dict(id=i, type="message.created", owner="alice", appeal_id=None)),
            )
        assert await anext(a, None) is None
        events.notify(
            None,
            1,
            "citizen_events",
            json.dumps(dict(id=90, type="message.created", owner="bob", appeal_id=None)),
        )
        packet = await anext(b)
        assert packet.startswith("id: 90\n") and "owner" not in packet
    finally:
        await a.aclose()
        await b.aclose()
    assert "alice" not in events._subscribers and "bob" not in events._subscribers
