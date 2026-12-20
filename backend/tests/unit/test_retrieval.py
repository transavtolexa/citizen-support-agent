from unittest.mock import AsyncMock

from citizen_support.core.schemas import Source
from citizen_support.retrieval import search


def passage(key: str, text: str | None = None) -> Source:
    return Source(
        source_id=key,
        document_id="inn",
        title="ИНН",
        section="Сведения",
        version="v1",
        excerpt=text or key,
        url="https://service.nalog.ru/inn.do",
    )


def test_rrf_intersection_duplicate_votes_and_identical_excerpts():
    a, b, c = map(passage, "abc")
    duplicate = passage("d", "b")
    assert search.fuse([a, a, b], [b, c, duplicate]) == [b, a, c]
    assert search.fuse([a, b], [b], k=1) == [b]


async def test_vector_cache_version_filters_and_no_private_text(monkeypatch):
    monkeypatch.setattr(search, "_cache", search.OrderedDict())
    embed = AsyncMock(return_value=[[1, 2]])
    monkeypatch.setattr(search.cloud, "embed", embed)
    for rev in ["1", "1", "2"]:
        await search.query_vector("ИНН", {"revision": rev})
    assert embed.await_count == 2
    assert "ИНН" not in repr(search._cache)
    for _ in range(2):
        await search.query_vector(search.REDACTED, {"revision": "1"})
    assert embed.await_count == 4
