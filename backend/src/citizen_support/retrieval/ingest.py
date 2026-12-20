"""Reproducible, allow-listed FNS HTML collection, usable without PostgreSQL."""

import argparse
import asyncio
import hashlib
import json
import re
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin, urlsplit

import httpx
import structlog
from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from citizen_support.core.schemas import Category

ROOT = Path("data/knowledge")
MAX_BYTES = 4_000_000
CHUNK_SIZE = 1100
HOSTS = {"www.nalog.gov.ru", "service.nalog.ru", "order.nalog.ru"}
log = structlog.get_logger(__name__)
Progress = Callable[[int, int], Awaitable[None]]


def digest(value: bytes | str) -> str:
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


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


def extract(doc: Document, content: bytes) -> list[Chunk]:
    soup = BeautifulSoup(content.decode("utf-8-sig"), "html.parser")
    if not soup.title or doc.match.casefold() not in soup.title.get_text().casefold():
        raise ValueError("Страница не соответствует реестру")
    body = soup.select_one("#pnlSvcFl") or soup.select_one(
        "#kt_content, #content, main, article, .page"
    )
    if body is None or "архивная публикация" in body.get_text().lower():
        raise ValueError("Не найден текст документа")
    for node in body.select(
        "nav, aside, script, style, footer, select, button, .content_list, .info-block, [hidden]"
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
        if tag.name in ("li", "div", "dd") and tag.find(
            ["p", "li", "tr", "div", "h2", "h3", "h4", "h5"]
        ):
            continue
        if tag.name != "tr" and tag.find_parent("tr"):
            continue
        value = " ".join(tag.get_text(" ", strip=True).replace("\xad", "").split())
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
                r"\bгород[ае]? Москв[аеы]|\bг\. Москв[аеы]",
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
    return list({(c.section, c.text): c for c in chunks}.values())


async def download(client: httpx.AsyncClient, url: str) -> bytes:
    for _ in range(4):
        Document.official(url)
        async with client.stream("GET", url, follow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers.get("location", ""))
                continue
            response.raise_for_status()
            if "text/html" not in response.headers.get("content-type", ""):
                raise ValueError("Ожидался HTML")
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
        content = (raw / f"{snapshot.original_hash}.html").read_bytes()
        if snapshot.url == doc.url and digest(content) == snapshot.original_hash:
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
                data = await download(client, doc.url)
            chunks = await asyncio.to_thread(extract, doc, data)
            snapshot = Snapshot(
                url=doc.url, original_hash=digest(data), downloaded=datetime.now(UTC)
            )
            replace_file(raw / f"{snapshot.original_hash}.html", data)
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
            if doc.url in by_url:
                # A page may support more than one reviewed answer. Index its body only once.
                primary = await by_url[doc.url]
                prepared = save(doc, root, primary.snapshot, [])
            else:
                job = asyncio.create_task(
                    prepare(doc, client, root, refresh=refresh, offline=offline)
                )
                by_url[doc.url] = job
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
