from datetime import datetime
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import httpx
import pytest

from citizen_support.retrieval.ingest import (
    CHUNK_SIZE,
    ROOT,
    Document,
    digest,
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


def test_periods_and_appendix_provenance():
    docs = {d.id: d for d in registry()}
    procedure = docs["declaration_online"]
    assert procedure.from_year is procedure.to_year is None
    instruction = docs["declaration_rules_2025"]
    assert instruction.from_year == instruction.to_year == 2025
    assert instruction.url == docs["order_declaration_2025"].url
    assert instruction.download_url.endswith(".docx")
    for key in ("education", "treatment"):
        form = docs[f"{key}_form"]
        rules = docs[f"{key}_rules"]
        assert form.url == rules.url == docs[f"order_{key}"].url
        assert form.download_url != rules.download_url
        assert form.from_year == rules.from_year == 2024
        with pytest.raises(ValueError, match="изменилось"):
            extract(form, b"tampered attachment")
    with pytest.raises(ValueError):
        Document.model_validate(instruction.model_dump() | {"from_year": 2026})


def test_certificate_pages_are_citable(monkeypatch):
    doc = next(d for d in registry() if d.id == "education_form")
    content = b"reviewed fixture"
    doc.appendix.sha256 = digest(content)
    pages = [
        SimpleNamespace(extract_text=lambda: "2710 1018\nФорма по КНД 1151158\nНомер справки"),
        SimpleNamespace(extract_text=lambda: "Данные обучаемого\nДостоверность и полноту"),
    ]
    monkeypatch.setattr(
        "citizen_support.retrieval.ingest.PdfReader",
        lambda stream, strict: SimpleNamespace(pages=pages),
    )
    a, b = extract(doc, content)
    assert a.text == "Форма по КНД 1151158 Номер справки"
    assert b.section.endswith("стр. 2") and b.text == "Данные обучаемого"


async def test_docx_allowlist_and_offline_replay(tmp_path):
    doc = next(d for d in registry() if d.id == "declaration_rules_2025")
    paragraphs = (
        "1. Общие правила.",
        "Продолжение.",
        "6. За пределами разбираемых пунктов.",
        "При заполнении первичной Декларации указывается номер корректировки.",
    )
    xml = "".join(f"<w:p><w:r><w:t>{part}</w:t></w:r></w:p>" for part in paragraphs)
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", f'<w:document xmlns:w="urn:test">{xml}</w:document>')
    content = buffer.getvalue()
    doc.appendix.sha256 = digest(content)
    responses = iter([content, b"unreviewed new edition"])

    def handle(request):
        assert str(request.url) == doc.download_url
        return httpx.Response(
            200,
            content=next(responses),
            headers={
                "Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        a = await prepare(doc, client, tmp_path, refresh=False, offline=False)
        b = await prepare(doc, client, tmp_path, refresh=True, offline=False)
        c = await prepare(doc, client, tmp_path, refresh=False, offline=True)
    assert a == b == c
    assert a.snapshot.url == doc.download_url
    assert [t.text for t in a.chunks[1:]] == [" ".join(paragraphs[:2]), paragraphs[-1]]
    assert (tmp_path / "raw" / doc.id / f"{digest(content)}.docx").read_bytes() == content


def test_archived_post_and_hidden_notice_are_distinct():
    doc = next(d for d in registry() if d.id == "payment_other")
    page = f"""<title>{doc.match}</title><article>
        <div class="single-news__time">Дата публикации: 30.11.2026 14:37</div>
        <div class="attention_red" style="display: none"><p>Архивная публикация</p></div>
        <p>Порядок уплаты за другого человека.</p></article>"""
    assert "Архивная" not in extract(doc, page.encode())[0].text
    with pytest.raises(ValueError, match="Архивная"):
        extract(doc, page.replace("none", "block").encode())
    with pytest.raises(ValueError, match="периода"):
        extract(doc, page.replace("30.11.2026", "01.01.2019").encode())


def test_unrelated_business_topics_and_local_exemptions_do_not_leak():
    docs = {d.id: d for d in registry()}
    ens, transport = docs["ens"], docs["transport"]
    page = f"""<title>{ens.match}</title><article>
        <h2>Что такое ЕНС?</h2><p>Общий порядок учёта начислений и платежей.</p>
        <h2>Сдача отчетности</h2><p>Срок подачи уведомления работодателем.</p></article>"""
    assert len(extract(ens, page.encode())) == 1
    page = f"""<title>{transport.match}</title><article>
        <h2>Льготы</h2><p>Транспортные средства, имеющие место нахождения в федеральной территории «Сириус»:</p>
        <ol><li>Специальные условия получения льготы для этой территории.</li></ol>
        <h2>Уплата</h2><p>Общий порядок уплаты транспортного налога.</p></article>"""
    assert [c.section for c in extract(transport, page.encode())] == ["Уплата"]


def test_residency_keeps_both_periods_from_one_personal_answer():
    doc = next(d for d in registry() if d.id == "residency")
    assert doc.category == "NDFL"
    general = "183 календарных дней в течение 12 следующих подряд месяцев"
    final = "с 1 января по 31 декабря"
    assert general in doc.answer and final in doc.answer
    html = f"""<title>{doc.match}</title><article>
        <p>Порядок обращения для организаций.</p>
        <div class="info-block"><div class="info-block__hidden">
            <p>По общему правилу физические лица находятся в РФ не менее {general}.</p>
            <p>Другой вопрос.</p>
            <p>Итоговый статус физического лица за год определяется {final}.</p>
        </div></div></article>"""
    (passage,) = extract(doc, html.encode())
    assert general in passage.text and final in passage.text
    assert "организаций" not in passage.text and "Другой" not in passage.text
    separate = html.replace("Другой вопрос.", '</p></div><div class="info-block__hidden"><p>')
    with pytest.raises(ValueError, match="резидентства"):
        extract(doc, separate.encode())
