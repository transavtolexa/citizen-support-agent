import json
import shutil
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text

from citizen_support.integrations import cloud
from citizen_support.retrieval.index import build, status
from citizen_support.retrieval.ingest import ROOT
from citizen_support.retrieval.search import search

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("mode", ["lexical", "vector", "hybrid"])
async def test_hybrid_ranks_and_filters(knowledge_index, mode):
    result = await search("Как узнать свой ИНН?", category="INN", mode=mode, kind="service")
    assert [s.document_id for s in result] == ["inn"]
    args = {
        "query": "обучение",
        "category": "TAX_DEDUCTION",
        "document_id": "education",
        "mode": mode,
    }
    assert not await search(**args, year=2023)
    assert (await search(**args, year=2025))[0].curated
    assert not await search(**args, kind="service")


async def test_revision_and_region_boundaries(knowledge_index, tmp_path, monkeypatch, database):
    original = ROOT / "sources.json"
    manifest = tmp_path / "sources.json"
    docs = json.loads(original.read_text())
    docs[0]["region"] = "Москва"
    docs[0]["audience"] = "business"
    docs[1]["region"] = "Москва"
    manifest.write_text(json.dumps(docs))
    query = "ИНН"
    try:
        # A distinct provider space must be indexed once, then reused.
        with monkeypatch.context() as context:
            space = uuid4()
            context.setattr(cloud, "embedding_space", lambda: f"test:{space}")
            stub = AsyncMock(wraps=cloud.embed)
            context.setattr(cloud, "embed", stub)
            await build(tmp_path, offline=True)
            assert stub.called
            stub.reset_mock()
            await build(tmp_path, offline=True)
            stub.assert_not_awaited()
            for mode in ("lexical", "hybrid", "vector"):
                hits = await search(query, category="INN", mode=mode, region="Москва")
                assert "inn" not in {s.document_id for s in hits}
                assert "registration" in {s.document_id for s in hits}
                assert not await search(
                    query, category="INN", mode=mode, region="Омск", document_id="registration"
                )
            async with database.connect() as conn:
                revision = await conn.scalar(text("select revision from kb_status"))
            docs[0]["answer"] += " Дополнительный факт для проверки обновления."
            manifest.write_text(json.dumps(docs))
            stub.reset_mock()
            stub.side_effect = cloud.CloudError("сбой")
            with pytest.raises(cloud.CloudError):
                await build(tmp_path, offline=True)
            stub.assert_awaited_once()
            assert len(stub.await_args.args[0]) == 1
            assert (await status())["state"] == "error"
            async with database.connect() as conn:
                assert await conn.scalar(text("select revision from kb_status")) == revision
    finally:
        shutil.copyfile(original, manifest)
        await build(tmp_path, offline=True)
