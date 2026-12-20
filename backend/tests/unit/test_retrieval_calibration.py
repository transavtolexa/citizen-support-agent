from pathlib import Path

from citizen_support.core.schemas import Source
from citizen_support.retrieval.benchmark import metrics, split_passage, stats
from citizen_support.retrieval.probes import EXTRA, development
from citizen_support.retrieval.search import fuse


def passage(key: str, text: str) -> Source:
    return Source(
        source_id=key,
        document_id="account",
        excerpt=text,
        section="",
        title="Личный кабинет",
        url="https://www.nalog.gov.ru/",
        version="v1",
    )


def test_supporting_passage_is_not_equivalent_to_document_hit():
    other = passage("a", "Авторизация с электронной подписью.")
    match = passage("b", "Получить регистрационную карту вы можете лично.")
    scores = metrics([EXTRA[0]], [[other, match]], 1)
    assert scores["document_recall"] == 1 and scores["passage_hit"] == 0
    assert metrics([EXTRA[0]], [[other, match]], 2)["passage_mrr"] == 0.5
    assert fuse(
        [other, match], [other, match], k=1, query="Где получить регистрационную карту?"
    ) == [match]


def test_benchmark_uses_only_development_and_scoped_synthetic_questions():
    cases = development(Path("data/evaluation/dev.jsonl").read_bytes()) + EXTRA
    assert len({c.key for c in cases}) == 20
    assert stats([1, 2]) == {"p50": 1.5}
    assert stats(list(range(1, 21))) == {"p50": 10.5, "p95": 19}
    chunks = split_passage("Слово. " * 150)
    assert len(chunks) == 2 and max(map(len, chunks)) <= 550
    assert " ".join(chunks).strip() == ("Слово. " * 150).strip()
