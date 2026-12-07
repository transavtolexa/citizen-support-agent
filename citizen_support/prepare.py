"""Validate the checkpoint 1 archive and build deterministic runtime data."""

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from .config import CATEGORIES, DATA_DIR


TITLES = {
    "fns_appeals": "ФНС России. Обращения граждан и организаций",
    "law_59": "Федеральный закон № 59-ФЗ",
    "law_152": "Федеральный закон № 152-ФЗ",
}
VERSIONS = {"law_59": "28.12.2024", "law_152": "24.06.2025"}
ARTICLE = re.compile(r"(?m)^Статья (\d+(?:\.\d+)?)\. .+")
PDF_NOISE = re.compile(
    r"(?m)^(?:КонсультантПлюс$|надежная правовая поддержка.*|"
    r"Документ предоставлен.*|Дата сохранения:.*|Федеральный закон от.*|"
    r"\(ред\. от.*|[\"«](?:О порядке рассмотрения|О персональных данных).*|"
    r"Российской Федерации[\"»]$|Федера\.\.\.$|www\.consultant\.ru.*)\n?"
)
FNS_EVIDENCE_SECTIONS = {
    "online": ("Обратиться в ФНС России", "Личный прием"),
    "reception": ("Личный прием", "Статистическая информация о работе"),
    "post": ("Иные формы обращения", "Электронные сервисы"),
    "deliver": ("Иные формы обращения", "Электронные сервисы"),
    "phone": ("Иные формы обращения", "Электронные сервисы"),
    "channels": ("Иные формы обращения", "Все сервисы"),
    "deadline": ("Порядок рассмотрения обращений", "Обратиться в ФНС России"),
}


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _verify_sources(data_dir: Path) -> dict:
    sources = _read_json(data_dir / "sources.json")
    for source in sources:
        raw = (data_dir / source["file"]).read_bytes()
        if len(raw) != source["bytes"] or hashlib.sha256(raw).hexdigest() != source["sha256"]:
            raise ValueError(f"Изменилась контрольная сумма исходного файла {source['file']}.")
    return {source["source_id"]: source for source in sources}


def _clean_law(path: Path) -> dict[str, str]:
    text = PDF_NOISE.sub("", path.read_text(encoding="utf-8"))
    # Editorial amendment lines are already represented in the version metadata.
    text = re.sub(r"\((?:в ред\.|часть [\d.]+ введена|пункт [\d.]+ введен)[^)]*\)", "", text)
    matches = list(ARTICLE.finditer(text))
    articles = {}
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        articles[match.group(1)] = " ".join(text[match.start():end].split())
    if not articles:
        raise ValueError(f"В {path.name} отсутствуют статьи.")
    return articles


def _clean_fns(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    return "\n\n".join(
        line.strip() for line in text.splitlines()
        if line.strip() and line.strip() not in {"^К началу страницы", "Перейти"}
    )


def _classifications(data_dir: Path) -> tuple[dict, dict]:
    grouped = defaultdict(list)
    with (data_dir / "raw/fns_data.csv").open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            value = int(row["G1"])
            if value < 0 or not row["GA"].strip() or not row["GB"].strip():
                raise ValueError("Некорректная строка в выгрузке ФНС.")
            grouped[row["GA"]].append({"topic": row["GB"].strip(), "count": value})
    mapping = _read_json(data_dir / "prepared/category_mapping.json")
    if set(mapping) != set(CATEGORIES):
        raise ValueError("Категории в карте и в приложении расходятся.")
    for codes in mapping.values():
        for code in codes:
            if code not in grouped:
                raise ValueError(f"В выгрузке отсутствует код {code}.")
    return dict(grouped), mapping


def _answer_sections(data_dir: Path, fns: str, laws: dict, sources: dict) -> list[dict]:
    sections = []
    ids = set()
    for row in _read_json(data_dir / "answer_sections.json"):
        chunk_id, source_id = row["id"], row["source"]
        if chunk_id in ids:
            raise ValueError(f"Повтор идентификатора фрагмента {chunk_id}.")
        ids.add(chunk_id)
        if source_id == "law_59":
            article = re.search(r"\d+(?:\.\d+)?", row["section"]).group()
            evidence = laws[source_id][article]
        else:
            start, end = FNS_EVIDENCE_SECTIONS[row["intent"]]
            evidence = fns.split(start, 1)[1].split(end, 1)[0].strip()
        if not evidence:
            raise ValueError(f"Нет исходного текста для {chunk_id}.")
        source = sources[source_id]
        sections.append({
            "chunk_id": chunk_id,
            "source_id": source_id,
            "title": TITLES[source_id],
            "section": row["section"],
            "url": source["url"],
            "version": VERSIONS.get(source_id, source["downloaded_on"]),
            "intent": row["intent"],
            "keywords": row["keywords"],
            "text": row["answer"],
            "evidence": evidence,
        })
    return sections


def prepare_data(data_dir: Path = DATA_DIR) -> dict:
    sources = _verify_sources(data_dir)
    grouped, mapping = _classifications(data_dir)
    fns = _clean_fns(data_dir / "prepared/fns_appeals.txt")
    laws = {law: _clean_law(data_dir / f"prepared/{law}.txt") for law in VERSIONS}
    sections = _answer_sections(data_dir, fns, laws, sources)
    summary = {
        "verified_raw_files": len(sources),
        "fns_rows": sum(map(len, grouped.values())),
        "fns_unique_codes": len(grouped),
        "fns_repeated_codes": sorted(code for code, rows in grouped.items() if len(rows) > 1),
        "law_articles": {law: len(articles) for law, articles in laws.items()},
        "answer_sections": len(sections),
        "answer_sections_by_source": dict(Counter(section["source_id"] for section in sections)),
    }
    output = data_dir / "processed"
    output.mkdir(parents=True, exist_ok=True)
    _write_json(output / "knowledge.json", {"sections": sections, "category_mapping": mapping})
    _write_json(output / "fns_topics.json", grouped)
    # Preserve the older privacy-law snapshot for provenance, without using it for drafts.
    _write_json(output / "law_articles.json", laws)
    _write_json(output / "summary.json", summary)
    return summary
