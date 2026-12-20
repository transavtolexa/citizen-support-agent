import pytest
from sqlalchemy import text

from citizen_support.core.config import settings
from citizen_support.integrations import cloud

pytestmark = pytest.mark.integration


async def test_slot_is_shared_and_released_after_exception(monkeypatch, database):
    monkeypatch.setattr(settings, "cloud_parallelism", 1)
    monkeypatch.setattr(settings, "cloud_timeout", 0.02)
    with pytest.raises(cloud.CloudError):
        async with cloud.quota(), cloud.quota():
            pytest.fail("quota exceeded")
    async with database.connect() as conn:
        assert await conn.scalar(text("SELECT owner IS NULL FROM cloud_slots WHERE slot=1"))
    async with cloud.quota():
        async with database.connect() as conn:
            assert await conn.scalar(text("SELECT owner IS NOT NULL FROM cloud_slots WHERE slot=1"))


async def test_mixed_requests_share_capacity_and_release_after_cancellation(monkeypatch, database):
    import asyncio

    monkeypatch.setattr(settings, "cloud_parallelism", 2)
    active = 0
    peak = 0
    started = asyncio.Event()
    release = asyncio.Event()

    async def hold():
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        if active == 2:
            started.set()
        try:
            await release.wait()
        finally:
            active -= 1

    workers = [
        asyncio.create_task(cloud._call(op, "fake", hold)) for op in ("embedding", "llm", "llm")
    ]
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        async with database.connect() as conn:
            assert (
                await conn.scalar(text("SELECT count(*) FROM cloud_slots WHERE owner IS NOT NULL"))
                == 2
            )
        workers[0].cancel()
    finally:
        release.set()
        await asyncio.gather(*workers, return_exceptions=True)
    assert peak == 2
    async with database.connect() as conn:
        assert not await conn.scalar(
            text("SELECT count(*) FROM cloud_slots WHERE owner IS NOT NULL")
        )
