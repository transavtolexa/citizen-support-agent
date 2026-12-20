"""Versioned FNS pages and selected normative appendices, usable without PostgreSQL."""

import argparse
import asyncio
import hashlib
import json
import re
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, date, datetime
from io import BytesIO
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin, urlsplit
from zipfile import BadZipFile, ZipFile

import httpx
import structlog
from bs4 import BeautifulSoup
from defusedxml.ElementTree import fromstring  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from citizen_support.core.schemas import Category

ROOT = Path("data/knowledge")
MAX_BYTES = 4_000_000
CHUNK_SIZE = 1100
HOSTS = {"www.nalog.gov.ru", "service.nalog.ru", "order.nalog.ru"}
log = structlog.get_logger(__name__)
Progress = Callable[[int, int], Awaitable[None]]
MIME = {
    "html": "text/html",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def digest(value: bytes | str) -> str:
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


class Appendix(BaseModel):
    """Only manually reviewed binaries can reach a parser."""

    model_config = ConfigDict(extra="forbid")
    url: str = Field(pattern=r"^https://www\.nalog\.gov\.ru/html/[\w./-]+\.(?:pdf|docx)$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selection: Literal["certificate_form", "certificate_rules", "declaration_rules"]


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z0-9_]+$")
    category: Category
    url: str
    title: str
    match: str
    publisher: str = "ФНС России"
    kind: Literal["service", "guide", "regulation"]
    reviewed: date
    from_year: int | None = None
    to_year: int | None = None
    region: str | None = None
    audience: str = "individual"
    answer: str = Field(min_length=30, max_length=CHUNK_SIZE)
    appendix: Appendix | None = Field(default=None, exclude_if=lambda value: value is None)

    @property
    def download_url(self) -> str:
        return self.appendix.url if self.appendix else self.url

    @property
    def extension(self) -> str:
        return self.appendix.url.rsplit(".", 1)[1] if self.appendix else "html"

    @model_validator(mode="after")
    def valid_scope(self) -> "Document":
        if self.to_year and self.from_year and self.to_year < self.from_year:
            raise ValueError("Неверный налоговый период")
        if self.appendix and (
            self.kind != "regulation"
            or (self.appendix.selection == "certificate_form") != (self.extension == "pdf")
        ):
            raise ValueError("Неверный формат приложения")
        return self

    @field_validator("url")
    @classmethod
    def official(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or parsed.netloc not in HOSTS:
            raise ValueError("Недопустимый адрес источника")
        return value


class Chunk(BaseModel):
    section: str
    text: str
    curated: bool = False


class Snapshot(BaseModel):
    url: str
    original_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    downloaded: datetime


class Prepared(BaseModel):
    document: Document
    snapshot: Snapshot | None
    chunks: list[Chunk]

    @property
    def version(self) -> str:
        # Page footers, counters and download timestamps must not trigger re-indexing.
        return digest(
            self.document.model_dump_json()
            + TypeAdapter(list[Chunk]).dump_json(self.chunks).decode()
        )


def registry(root: Path = ROOT) -> list[Document]:
    docs = TypeAdapter(list[Document]).validate_json((root / "sources.json").read_bytes())
    if not docs or len({d.id for d in docs}) != len(docs):
        raise ValueError("Пустой реестр или повторные идентификаторы")
    return docs


def split_text(value: str) -> Iterator[str]:
    """Prefer complete sentences, then words. Keep article numbers with the reference."""
    while len(value) > CHUNK_SIZE:
        head = value[:CHUNK_SIZE]
        limit = head.rfind(". ") + 1
        if limit < CHUNK_SIZE // 2:
            limit = head.rfind(" ")
        if limit < 1:
            limit = CHUNK_SIZE
        yield value[:limit].strip()
        value = value[limit:].lstrip()
    if value:
        yield value


def _appendix(spec: Appendix, content: bytes, match: str) -> list[Chunk]:
    if digest(content) != spec.sha256:
        raise ValueError("Приложение изменилось, требуется сверка")
    chunks = []
    try:
        if spec.selection == "certificate_form":
            reader = PdfReader(BytesIO(content), strict=True)
            for number, page in enumerate(reader.pages, start=1):
                lines = page.extract_text().splitlines()
                # Omit the barcode, blank boxes and the signature block of the empty form.
                body = " ".join(
                    line
                    for line in lines
                    if re.search("[а-яА-Я]", line)
                    and not re.match(r"^(КПП|ИНН$|Приложение|к приказу|от «)", line)
                ).split("Достоверность и полноту")[0]
                body = " ".join(body.split())
                for part in split_text(body):
                    chunks.append(Chunk(section=f"Приложение № 1, стр. {number}", text=part))
        else:
            with ZipFile(BytesIO(content)) as archive:
                info = archive.getinfo("word/document.xml")
                if info.file_size > MAX_BYTES:
                    raise ValueError("Слишком большой XML")
                tree = fromstring(archive.read(info), forbid_dtd=True)
            paragraphs = [
                " ".join("".join(t.text or "" for t in p.iterfind(".//{*}t")).split())
                for p in tree.iterfind(".//{*}p")
            ]
            # Numbered clauses are stable within the pinned edition. Retain continuations.
            groups: dict[str, list[str]] = {}
            for paragraph in paragraphs:
                if re.match(r"^\d+\. ", paragraph):
                    number_text = paragraph.partition(".")[0]
                    if number_text == "6":
                        break
                    groups[number_text] = [paragraph]
                elif paragraph and groups:
                    groups[next(reversed(groups))].append(paragraph)
            if spec.selection == "declaration_rules":
                groups["номер корректировки"] = [
                    p for p in paragraphs if p.startswith("При заполнении первичной Декларации")
                ]
            for title, lines in groups.items():
                paragraph = " ".join(lines)
                if CHUNK_SIZE < len(paragraph) < CHUNK_SIZE + 100:
                    pivot = paragraph.find(", ", len(paragraph) // 2, CHUNK_SIZE) + 1
                    if pivot:
                        chunks.append(
                            Chunk(section=f"Приложение № 2, {title}", text=paragraph[:pivot])
                        )
                        paragraph = paragraph[pivot:].strip()
                for part in split_text(paragraph):
                    chunks.append(Chunk(section=f"Приложение № 2, {title}", text=part))
    except (PdfReadError, BadZipFile, KeyError) as exc:
        raise ValueError("Не удалось прочитать приложение") from exc
    if not chunks or match.casefold() not in " ".join(c.text for c in chunks).casefold():
        raise ValueError("Приложение не соответствует реестру")
    return chunks


def _applicable(doc: Document, chunk: Chunk) -> bool:
    """Keep procedure text and suppress menus, obsolete form lists and business deadlines."""
    section, value = chunk.section, chunk.text
    if doc.id == "forms":
        # The table mixes 6-NDFL, historical 3-NDFL and unrelated instructions.
        return "В данном разделе" in value
    if doc.id == "ens":
        return section.startswith(
            (
                "Что такое ЕНС",
                "У кого есть ЕНС",
                "Как узнать о состоянии",
                "Что делать, если не согласны",
                "Налоги, уплачиваемые единым",
                "Сервисы для уплаты",
                "Как вернуть положительный",
                "Зарезервированная сумма",
                "Резерв, самостоятельно сформированный",
                "Взыскание задолженности",
            )
        )
    if doc.id == "notification_2026" and (
        len(value) < 80 or value == section or value.startswith("Уведомление:")
    ):
        return False
    if doc.id == "registration" and section.startswith(
        ("Учет адвокатов", "Учет физических лиц, оказывающих")
    ):
        return False
    if doc.kind == "service" and re.search(
        r"обработк[ауи] персональных данных|Гарантирую, что представленная|"
        r"^Настоящее согласие|^Дополнительная информация|^Код регистрирующего|"
        r"^Физическое лицо / индивидуальный",
        value,
        re.I,
    ):
        return False
    return not re.search(
        r"^Личный кабинет для физических лиц\n|^Уплата налогов и пошлин физических лиц\n|"
        r"^Статистическая информация о работе|^Образец жалобы \(|"
        r"^Коды классификации доходов бюджета$|^Получить социальный вычет можно несколькими способами:$",
        value,
    )


def extract(doc: Document, content: bytes) -> list[Chunk]:
    if doc.appendix:
        return _appendix(doc.appendix, content, doc.match)
    soup = BeautifulSoup(content.decode("utf-8-sig"), "html.parser")
    if not soup.title or doc.match.casefold() not in soup.title.get_text().casefold():
        raise ValueError("Страница не соответствует реестру")
    body = soup.select_one("#pnlSvcFl") or soup.select_one(
        "#kt_content, #content, main, article, .page"
    )
    if body is None:
        raise ValueError("Не найден текст документа")
    # Recent FNS posts contain a hidden archive banner even on the publication date.
    # Only use a dated posting reviewed within 90 days. Never bypass a visible warning.
    published = body.select_one(".single-news__time")
    if published:
        stamp = re.search(r"\d{2}\.\d{2}\.\d{4}", published.get_text())
        if (
            not stamp
            or not 0 <= (doc.reviewed - datetime.strptime(stamp[0], "%d.%m.%Y").date()).days <= 90
        ):
            raise ValueError("Публикация вне периода проверки")
        for warning in body.select(".attention_red[style]"):
            if re.fullmatch(r"display:\s*none;?", str(warning["style"]).strip()):
                warning.decompose()
    if "архивная публикация" in body.get_text().lower():
        raise ValueError("Архивная публикация")
    if doc.id == "residency":
        # Only the individual FAQ puts both time windows in the same answer.
        # The default cleaner discards collapsed blocks, including this answer.
        for answer in body.select(".info-block__hidden"):
            paragraphs = [" ".join(p.get_text(" ", strip=True).split()) for p in answer.select("p")]
            criteria = [
                p
                for p in paragraphs
                if "физические лица" in p
                and "183 календарных дней в течение 12 следующих подряд месяцев" in p
            ]
            annual = [
                p
                for p in paragraphs
                if "статус физического лица" in p and "с 1 января по 31 декабря" in p
            ]
            if criteria and annual:
                passage = "\n".join((criteria[0], annual[0]))
                if len(passage) <= CHUNK_SIZE:
                    return [Chunk(section="Часто задаваемые вопросы", text=passage)]
        raise ValueError("Не удалось сопоставить общий и годовой критерии резидентства")
    for node in body.select(
        "nav, aside, script, style, footer, select, button, .content_list, .info-block, [hidden], .share"
    ):
        node.decompose()

    chunks: list[Chunk] = []
    section = doc.title
    lines: list[str] = []
    skip = False

    def flush() -> None:
        if lines:
            chunks.append(Chunk(section=section, text="\n".join(lines)))
            lines.clear()

    for tag in body.select("h1,h2,h3,h4,h5,p,li,tr,dt,dd,div"):
        if tag.name in ("li", "div", "dd", "p") and tag.find(
            ["p", "li", "tr", "div", "h2", "h3", "h4", "h5"]
        ):
            continue
        if tag.name != "tr" and tag.find_parent("tr"):
            continue
        value = " ".join(tag.get_text(" ", strip=True).replace("\xad", "").split())
        if doc.id in ("education", "treatment") and re.search(
            r"до 01\.01\.2024|^50 000 рублей в год|^договор с образовательным учреждением|^справка, подтверждающая очную форму|"
            r"^документы, подтверждающие факт опекунства|^плат[её]жные документы.*(?:обучение|страховых взносов)|"
            r"^договор добровольного медицинского страхования",
            value,
            re.I,
        ):
            continue
        if doc.id == "transport" and "имеющие место нахождения в федеральной территории" in value:
            # The list following this paragraph applies to Sirius alone.
            flush()
            skip = True
            continue
        if doc.id == "treatment" and value.startswith(
            ("рецептурный бланк", "При оплате лечения", "Начиная с расходов")
        ):
            flush()
        if doc.id == "account_notice" and value.startswith(
            (
                "Налоговые уведомления одновременно",
                "При сумме начислений",
                "Если налоговое уведомление",
            )
        ):
            # Delivery exceptions and regional MFC coverage belong to the annual campaign.
            continue
        if tag.name.startswith("h"):
            flush()
            section = value[:240] or doc.title
            # Only general guidance from pages that also cover business or regional rules.
            skip = bool(
                re.search(
                    r"бухгалтерск|инн индивидуального предпринимателя|инн юридического|"
                    r"инн иностранного|иностранн.*организац|для индивидуальных предпринимателей|"
                    r"для организаций|льготы в регионе|особенности в регионе|области$|республики$",
                    section,
                    re.I,
                )
            )
        elif (
            not skip
            and len(value) >= 24
            and not re.search(
                r"для юридических лиц|для индивидуальных предпринимателей|ИП и организаци|"
                r"наверх|содержание страницы|скачать (файл|документ)|дата обновления|"
                r"\bгород[ае]? Москв[аеы]|\bг\. Москв[аеы]|УФНС России по Амурской области|"
                r"Жители Амурской области|^Для отдельных категорий граждан действуют свои правила",
                value,
                re.I,
            )
        ):
            for line in split_text(value):
                if len("\n".join([*lines, line])) > CHUNK_SIZE:
                    flush()
                lines.append(line)
    flush()
    if not chunks:
        raise ValueError("Нет содержательных фрагментов")
    return list({c.text: c for c in chunks if _applicable(doc, c)}.values())


async def download(client: httpx.AsyncClient, url: str, extension: str = "html") -> bytes:
    for _ in range(4):
        Document.official(url)
        async with client.stream("GET", url, follow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers.get("location", ""))
                continue
            response.raise_for_status()
            if (
                response.headers.get("content-type", "").partition(";")[0].strip()
                != MIME[extension]
            ):
                raise ValueError("Неожиданный тип документа")
            data = bytearray()
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > MAX_BYTES:
                    raise ValueError("Слишком большой документ")
                data.extend(chunk)
            return bytes(data)
    raise ValueError("Слишком много перенаправлений")


def replace_file(path: Path, data: bytes) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def cached(doc: Document, raw: Path) -> tuple[Snapshot, list[Chunk]] | None:
    try:
        snapshot = Snapshot.model_validate_json((raw / "latest.json").read_bytes())
        content = (raw / f"{snapshot.original_hash}.{doc.extension}").read_bytes()
        if snapshot.url == doc.download_url and digest(content) == snapshot.original_hash:
            return snapshot, extract(doc, content)
    except (ValueError, FileNotFoundError):
        pass
    return None


async def prepare(
    doc: Document,
    client: httpx.AsyncClient,
    root: Path,
    *,
    refresh: bool,
    offline: bool,
) -> Prepared:
    raw = root / "raw" / doc.id
    raw.mkdir(parents=True, exist_ok=True)
    previous = await asyncio.to_thread(cached, doc, raw)
    if not offline and (refresh or previous is None):
        try:
            async with asyncio.timeout(10):
                data = await download(client, doc.download_url, doc.extension)
            chunks = await asyncio.to_thread(extract, doc, data)
            snapshot = Snapshot(
                url=doc.download_url, original_hash=digest(data), downloaded=datetime.now(UTC)
            )
            replace_file(raw / f"{snapshot.original_hash}.{doc.extension}", data)
            replace_file(raw / "latest.json", snapshot.model_dump_json().encode())
            previous = snapshot, chunks
        except (ValueError, httpx.HTTPError, TimeoutError) as exc:
            code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            log.warning(
                "source_unavailable",
                document=doc.id,
                status=code,
                error=type(exc).__name__,
                cached=previous is not None,
            )
    current, chunks = previous or (None, [])
    return save(doc, root, current, chunks)


def save(doc: Document, root: Path, current: Snapshot | None, chunks: list[Chunk]) -> Prepared:
    parsed = root / "processed" / doc.id
    parsed.mkdir(parents=True, exist_ok=True)
    result = Prepared(
        document=doc,
        snapshot=current,
        chunks=[
            Chunk(section="Краткая справка проекта", text=doc.answer, curated=True),
            *chunks,
        ],
    )
    replace_file(parsed / f"{result.version}.json", result.model_dump_json(indent=2).encode())
    return result


async def collect(
    root: Path = ROOT,
    *,
    refresh: bool = False,
    offline: bool = False,
    progress: Progress | None = None,
) -> list[Prepared]:
    docs = registry(root)
    guard = asyncio.Semaphore(3)
    completed = 0
    by_url: dict[str, asyncio.Future[Prepared]] = {}

    async def one(doc: Document) -> Prepared:
        nonlocal completed
        async with guard:
            if doc.download_url in by_url:
                # A page may support more than one reviewed answer. Index its body only once.
                primary = await by_url[doc.download_url]
                prepared = save(doc, root, primary.snapshot, [])
            else:
                job = asyncio.create_task(
                    prepare(doc, client, root, refresh=refresh, offline=offline)
                )
                by_url[doc.download_url] = job
                prepared = await job
            completed += 1
            if progress:
                await progress(completed, len(docs))
            return prepared

    async with httpx.AsyncClient(
        timeout=5,
        headers={"User-Agent": "CitizenSupportAgent/1.0 (educational FNS knowledge base)"},
    ) as client:
        return await asyncio.gather(*(one(doc) for doc in docs))


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Сбор открытых материалов ФНС")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--refresh", action="store_true", help="Заново скачать страницы из реестра")
    source.add_argument(
        "--offline", action="store_true", help="Использовать сохранённые копии и справки"
    )
    return parser.parse_args()


if __name__ == "__main__":
    options = arguments()
    corpus = asyncio.run(collect(refresh=options.refresh, offline=options.offline))
    print(json.dumps({entry.document.id: len(entry.chunks) for entry in corpus}))
