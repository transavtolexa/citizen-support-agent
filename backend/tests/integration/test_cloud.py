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
