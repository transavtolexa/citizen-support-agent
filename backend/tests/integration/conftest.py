import os
import shutil
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine

from citizen_support.core.config import settings
from citizen_support.database.db import engine


@pytest_asyncio.fixture(scope="session")
async def database() -> AsyncIterator[AsyncEngine]:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to use a migrated, isolated database")
    if (
        url != settings.database_url
        or not url.endswith("_test")
        or settings.embedding_api_key
        or settings.llm_api_key
    ):
        pytest.fail(
            "Tests require a separate *_test database, matching DATABASE_URL and empty keys"
        )
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(scope="session")
async def knowledge_index(database: AsyncEngine, tmp_path_factory: pytest.TempPathFactory) -> None:
    from citizen_support.retrieval.index import build

    root = tmp_path_factory.mktemp("knowledge")
    shutil.copyfile("data/knowledge/sources.json", root / "sources.json")
    await build(root=root, offline=True)
