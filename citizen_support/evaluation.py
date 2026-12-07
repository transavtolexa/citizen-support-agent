"""Run the same checkpoint evaluation against the baseline or LLM pipeline."""

import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import median

from .config import CATEGORIES, MAX_INPUT_LENGTH

PRIORITIES = ("обычный", "повышенный", "срочный")


def _load_cases(path: Path) -> tuple[list[dict], str]:
    content = path.read_bytes()
    cases = []
    ids = set()
    texts = set()
    for number, line in enumerate(content.decode("utf-8-sig").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
            if not isinstance(case, dict):
                raise ValueError("ожидался JSON-объект")
            case_id = case["id"]
            if not isinstance(case_id, str) or not case_id.strip() or case_id in ids:
                raise ValueError("пустой или повторяющийся ID")
            if not isinstance(case["text"], str) or not case["text"].strip():
                raise ValueError("пустой текст обращения")
            if len(case["text"]) > MAX_INPUT_LENGTH:
                raise ValueError("текст обращения превышает лимит пайплайна")
            normalized_text = " ".join(case["text"].lower().split())
            if normalized_text in texts:
                raise ValueError("повторяющийся текст обращения")
            if case["category"] not in CATEGORIES or case["priority"] not in PRIORITIES:
                raise ValueError("неизвестная категория или приоритет")
            if not isinstance(case["recipient_role"], str) or not case["recipient_role"].strip():
                raise ValueError("отсутствует роль адресата")
            if type(case["needs_human"]) is not bool:
                raise ValueError("needs_human должен быть true или false")
            source_ids = case["expected_source_ids"]
            if not isinstance(source_ids, list) or not all(
                isinstance(source, str) and source.strip() for source in source_ids
            ):
                raise ValueError("expected_source_ids должен содержать идентификаторы источников")
        except (ValueError, KeyError) as error:
            raise ValueError(f"{path.name}:{number}: {error}") from error
        ids.add(case_id)
        texts.add(normalized_text)
        cases.append(case)
    if not cases:
        raise ValueError(f"{path.name}: нет размеченных обращений")
    return cases, hashlib.sha256(content).hexdigest()


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def _source_ids(chunks: list[dict]) -> list[str]:
    return list(dict.fromkeys(chunk["source_id"] for chunk in chunks))


def _score_case(case: dict, result: dict) -> dict:
    retrieved = result["retrieved"]
    cited = result["sources"]
    retrieved_chunks = {chunk["chunk_id"]: chunk for chunk in retrieved}
    retrieved_source_ids = _source_ids(retrieved)
    cited_source_ids = _source_ids(cited)
    expected_source_ids = set(case["expected_source_ids"])
    is_draft = result["status"] == "draft"
    return {
        "id": case["id"],
        "expected_category": case["category"],
        "category": result["category"],
        "expected_priority": case["priority"],
        "priority": result["priority"],
        "expected_recipient_role": case["recipient_role"],
        "recipient_role": result["recipient_role"],
        "expected_needs_human": case["needs_human"],
        "needs_human": result["needs_human"],
        "status": result["status"],
        "mode": result["mode"],
        "model": result["model"],
        "expected_source_ids": case["expected_source_ids"],
        "retrieved_source_ids": retrieved_source_ids,
        "cited_source_ids": cited_source_ids,
        "retrieval_hit": bool(expected_source_ids.intersection(retrieved_source_ids)),
        "citation_hit": bool(expected_source_ids.intersection(cited_source_ids)),
        "citation_structure_valid": (
            is_draft and bool(cited) and all(
                retrieved_chunks.get(chunk["chunk_id"]) == chunk
                and chunk["url"]
                and f"[{chunk['chunk_id']}]" in result["draft"]
                for chunk in cited
            )
        ),
        "elapsed_ms": result["elapsed_ms"],
    }


def _classification_scores(rows: list[dict]) -> tuple[dict, dict, float]:
    predicted = Counter(row["category"] for row in rows)
    expected = Counter(row["expected_category"] for row in rows)
    pairs = Counter((row["expected_category"], row["category"] or "unclassified") for row in rows)
    columns = list(CATEGORIES) + sorted({p for _, p in pairs} - set(CATEGORIES))
    matrix = {
        category: {prediction: pairs[category, prediction] for prediction in columns}
        for category in CATEGORIES
    }
    by_category = {}
    f1_scores = []
    for category in CATEGORIES:
        tp = pairs[category, category]
        total = expected[category] + predicted[category]
        raw_f1 = 2 * tp / total if total else None
        if raw_f1 is not None:
            f1_scores.append(raw_f1)
        by_category[category] = {
            "support": expected[category],
            "precision": _rate(tp, predicted[category]),
            "recall": _rate(tp, expected[category]),
            "f1": round(raw_f1, 6) if raw_f1 is not None else None,
        }
    return matrix, by_category, round(sum(f1_scores) / len(f1_scores), 6)


def run(pipeline, data_path: str | Path) -> dict:
    """Return metrics and case-level predictions with no appeal or draft text."""
    path = Path(data_path)
    cases, checksum = _load_cases(path)
    rows = [_score_case(case, pipeline.process(case["text"])) for case in cases]
    matrix, by_category, macro_f1 = _classification_scores(rows)
    total = len(rows)
    expected_reviews = sum(row["expected_needs_human"] for row in rows)
    predicted_reviews = sum(row["needs_human"] for row in rows)
    true_reviews = sum(row["expected_needs_human"] and row["needs_human"] for row in rows)
    false_reviews = predicted_reviews - true_reviews
    missed_reviews = expected_reviews - true_reviews
    source_rows = [row for row in rows if row["expected_source_ids"]]
    drafts = [row for row in rows if row["status"] == "draft"]
    source_drafts = [row for row in drafts if row["expected_source_ids"]]
    errors = sum(row["status"] == "error" for row in rows)

    correct_categories = sum(row["category"] == row["expected_category"] for row in rows)
    correct_priorities = sum(row["priority"] == row["expected_priority"] for row in rows)
    correct_recipients = sum(row["recipient_role"] == row["expected_recipient_role"] for row in rows)
    retrieval_hits = sum(row["retrieval_hit"] for row in source_rows)
    citation_hits = sum(row["citation_hit"] for row in source_drafts)
    valid_citations = sum(row["citation_structure_valid"] for row in drafts)

    return {
        "dataset": path.name,
        "dataset_sha256": checksum,
        "mode": sorted({row["mode"] for row in rows}),
        "models": sorted({row["model"] for row in rows if row["model"]}),
        "counts": {
            "cases": total,
            "expected_reviews": expected_reviews,
            "predicted_reviews": predicted_reviews,
            "correct_reviews": true_reviews,
            "unnecessary_reviews": false_reviews,
            "missed_reviews": missed_reviews,
            "source_labeled_cases": len(source_rows),
            "source_labeled_drafts": len(source_drafts),
            "drafts": len(drafts),
            "errors": errors,
        },
        "metrics": {
            "category_accuracy": _rate(correct_categories, total),
            "category_macro_f1": macro_f1,
            "priority_accuracy": _rate(correct_priorities, total),
            "recipient_accuracy": _rate(correct_recipients, total),
            "review_recall": _rate(true_reviews, expected_reviews),
            "review_precision": _rate(true_reviews, predicted_reviews),
            "unnecessary_review_rate": _rate(false_reviews, total - expected_reviews),
            "missed_review_rate": _rate(missed_reviews, expected_reviews),
            "draft_coverage": _rate(len(drafts), total),
            "retrieval_source_hit_rate": _rate(retrieval_hits, len(source_rows)),
            "citation_source_hit_rate": _rate(citation_hits, len(source_drafts)),
            "draft_citation_structure_rate": _rate(valid_citations, len(drafts)),
            "operational_error_rate": _rate(errors, total),
            "median_pipeline_ms": round(median(row["elapsed_ms"] for row in rows), 3),
        },
        "category_confusion_matrix": matrix,
        "categories": by_category,
        "cases": rows,
    }
