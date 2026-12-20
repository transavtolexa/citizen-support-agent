import json
import shutil
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text

from citizen_support.integrations import cloud
from citizen_support.retrieval.index import IndexUnavailable, build, status
from citizen_support.retrieval.ingest import ROOT
from citizen_support.retrieval.search import search

pytestmark = pytest.mark.integration


async def test_initial_build_and_space_change(knowledge_index, database, monkeypatch):
    stub = AsyncMock()
    monkeypatch.setattr(cloud, "embed", stub)
    original_space = cloud.embedding_space()
    async with database.begin() as conn:
        revision = await conn.scalar(text("SELECT revision FROM kb_status"))
        await conn.execute(text("UPDATE kb_status SET revision=NULL, space=NULL"))
    try:
        with pytest.raises(IndexUnavailable):
            await search("Вопрос об ИНН", category="INN")
    finally:
        async with database.begin() as conn:
            await conn.execute(
                text("UPDATE kb_status SET revision=:revision, space=:space"),
                {"revision": revision, "space": original_space},
            )
    assert (await status())["state"] == "ready"
    monkeypatch.setattr(cloud, "embedding_space", lambda: "new-provider")
    assert (await status())["state"] == "pending"
    for mode in ("lexical", "hybrid", "vector"):
        with pytest.raises(IndexUnavailable):
            await search("Вопрос об ИНН", category="INN", mode=mode)
    stub.assert_not_awaited()


async def test_index_changed_while_embedding(knowledge_index, database, monkeypatch):
    embed = cloud.embed

    async def publish_during_search(batch):
        async with database.begin() as conn:
            await conn.execute(text("UPDATE kb_status SET revision='new-revision'"))
        return await embed(batch)

    monkeypatch.setattr(cloud, "embed", publish_during_search)
    async with database.connect() as conn:
        revision = await conn.scalar(text("SELECT revision FROM kb_status"))
    try:
        with pytest.raises(IndexUnavailable, match="изменился"):
            await search("Вопрос об ИНН во время публикации", category="INN")
    finally:
        async with database.begin() as conn:
            await conn.execute(text("UPDATE kb_status SET revision=:r"), {"r": revision})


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


async def test_reviewed_card_checks_applicability_without_embedding(knowledge_index, monkeypatch):
    embed = AsyncMock(side_effect=AssertionError("unexpected embedding"))
    monkeypatch.setattr(cloud, "embed", embed)
    args = {"query": "обучение", "document_id": "education", "curated_only": True}
    hits = await search(**args, category="TAX_DEDUCTION", year=2025)
    assert len(hits) == 1 and hits[0].curated and hits[0].document_id == "education"
    assert not await search(**args, category="TAX_DEDUCTION", year=2023)
    assert not await search(**args, category="TAX_DEDUCTION", year=2099)
    assert not await search(**args, category="ACCOUNT", year=2025)
    assert not await search(
        **args, category="TAX_DEDUCTION", year=2025, region="Москва", regional_only=True
    )
    assert not await search(
        "Ставка налога на землю",
        category="PROPERTY",
        region="Москва",
        regional_only=True,
        mode="lexical",
    )
    embed.assert_not_awaited()


async def test_login_after_handoff_uses_reviewed_card(knowledge_index, monkeypatch):
    from pydantic import SecretStr

    from citizen_support.agent.planning import local_plan
    from citizen_support.agent.policy import Plan, make_task
    from citizen_support.agent.workflow import respond
    from citizen_support.core.config import settings

    previous = make_task(local_plan("Соедините с оператором", [])[0], 1)
    question = "- Как войти в личный кабинет налогоплательщика?"
    echo = local_plan(question, [])[0]
    echo.action, echo.question, echo.continues = "clarify", question, 1
    generate = AsyncMock(return_value=Plan(intents=[echo]))
    monkeypatch.setattr(settings, "llm_api_key", SecretStr("fake"))
    monkeypatch.setattr(cloud, "generate", generate)
    old, reply = await respond(question, [previous], [question])
    assert old == previous and old.requires_human
    assert reply.decision == "ANSWER" and "ЕСИА" in reply.reply
    assert [s.document_id for s in reply.draft.sources] == ["account"]
    generate.assert_awaited_once()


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
                regional = await search(
                    query, category="INN", mode=mode, region="Москва", regional_only=True
                )
                assert {s.document_id for s in regional} == {"registration"}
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
            assert await search(query, category="INN", mode="lexical", region="Москва")
    finally:
        shutil.copyfile(original, manifest)
        await build(tmp_path, offline=True)
