from datetime import datetime

import httpx
import pytest

from citizen_support.retrieval.ingest import (
    CHUNK_SIZE,
    ROOT,
    Document,
    download,
    extract,
    prepare,
    registry,
    split_text,
)


def test_seven_categories_and_reviewed_references():
    docs = registry(ROOT)
    assert len({doc.category for doc in docs}) == 7
    assert all(not d.to_year or d.to_year >= (d.from_year or 0) for d in docs)
    assert all(d.reviewed.year >= 2026 for d in docs)


def test_sections_chunks_and_source_identity():
    doc = registry()[0]
    para = "Порядок учёта по ст. 84 НК РФ. " * 56
    page = f"""
    <title>Сервис ИНН</title><article>
      <nav>Лишнее меню с очень большим количеством текста</nav>
      <h2>Порядок</h2><p>{para}</p>
      <script>alert("текст не для поиска")</script>
      <h2>Правила</h2><p>Полезный абзац с сохранением статьи 219 НК РФ</p>
    </article>"""
    chunks = extract(doc, page.encode())
    assert [c.section for c in chunks] == ["Порядок", "Порядок", "Правила"]
    assert " ".join(c.text for c in chunks[:2]) == para.strip()
    assert "219 НК РФ" in chunks[-1].text
    assert max(map(len, split_text("с" * 5000))) <= CHUNK_SIZE
    for invalid in [
        page.replace("ИНН", "не найдено"),
        page.replace("Порядок", "Архивная публикация"),
    ]:
        with pytest.raises(ValueError):
            extract(doc, invalid.encode())


@pytest.mark.parametrize(
    "url",
    [
        "http://www.nalog.gov.ru",
        "https://service.nalog.ru.host.ru",
        "https://www.nalog.gov.ru@other.ru/",
    ],
)
async def test_redirect_host_is_checked(url):
    with pytest.raises(ValueError):
        Document.official(url)
    transport = httpx.MockTransport(lambda req: httpx.Response(302, headers={"Location": url}))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(ValueError):
            await download(client, registry()[0].url)


async def test_refresh_idempotence_and_failure_recovery(tmp_path):
    doc = registry()[0]
    html = "<title>ИНН</title><article><p>Как узнать свой ИНН на сайте ФНС</p></article>"
    replies = iter(
        [
            httpx.Response(200, html=body)
            for body in [html, html + "  ", html.replace("ФНС", "ФНС России")]
        ]
        + [httpx.Response(500)]
    )
    transport = httpx.MockTransport(lambda req: next(replies))
    async with httpx.AsyncClient(transport=transport) as client:
        first = await prepare(doc, client, tmp_path, offline=True, refresh=False)
        assert not first.snapshot and first.chunks[0].curated
        a, b, c, d, e = [
            await prepare(doc, client, tmp_path, offline=False, refresh=flag)
            for flag in [False, False, True, True, True]
        ]
    assert a.version == b.version == c.version != d.version
    assert a.snapshot.original_hash != c.snapshot.original_hash
    assert d == e and isinstance(e.snapshot.downloaded, datetime)
    assert len(list((tmp_path / "raw" / doc.id).glob("*.html"))) == 3
