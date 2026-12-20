"""Integrity checks and export-only preparation for human evaluation."""

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import Field

from citizen_support.agent.policy import DOCUMENTS
from citizen_support.core.privacy import mask
from citizen_support.core.schemas import ROUTES
from evaluation.schema import Case, Record

type Split = Literal["dev", "control"]
DATA = Path(__file__).resolve().parents[1] / "data"
ROOT = DATA / "evaluation"
REGISTRY = DATA / "knowledge" / "sources.json"


class Audit(Record):
    """One sign-off per reviewed appeal, bound to the exact reference edition."""

    dataset_sha256: str
    id: str
    task_count: int = Field(ge=1)
    reviewer: str
    classification: bool
    decisions: bool
    evidence: bool
    clarification: bool
    notes: str | None = None


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_rows[T: Record](path: Path, schema: type[T]) -> list[T]:
    rows = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        try:
            rows.append(schema.model_validate_json(line, strict=True))
        except ValueError:
            # Never include free text from imported answers in error messages.
            raise ValueError(f"{path.name}:{number}: invalid {schema.__name__}") from None
    return rows


def dataset(split: Split) -> list[Case]:
    path = ROOT / f"{split}.jsonl"
    manifest = json.loads((ROOT / "manifest.json").read_text())
    version = manifest[split]
    rows = read_rows(path, Case)
    if digest(path) != version["sha256"] or Counter(c.group for c in rows) != version["groups"]:
        raise ValueError(f"Dataset {split} differs from the frozen edition")
    return rows


def inspect_splits(dev: list[Case], control: list[Case]) -> None:
    families = {part for c in dev for part in c.family.split("+")}
    if families.intersection(part for c in control for part in c.family.split("+")):
        raise ValueError("A situation occurs on both sides of the split")
    cases = dev + control
    if len(set(c.id for c in cases)) != len(cases) or len(
        {c.prompt.casefold() for c in cases}
    ) != len(cases):
        raise ValueError("Duplicate case")
    registry = {d["id"]: d["category"] for d in json.loads(REGISTRY.read_text())}
    for c in cases:
        if c.prompt != mask(c.prompt) or (len(c.tasks) > 1) != (c.group == "compound"):
            raise ValueError(f"{c.id}: invalid group or unmasked text")
        for t in c.tasks:
            if t.recipient != ROUTES[t.category] or t.subcategory not in DOCUMENTS[t.category]:
                raise ValueError(f"{c.id}: unknown route")
            if any(registry.get(doc) != t.category for doc in t.evidence):
                raise ValueError(f"{c.id}: invalid document")
            if any(mask(d.reply) != d.reply for d in t.clarify):
                raise ValueError(f"{c.id}: unmasked clarification")


def validate_audit(split: Split, path: Path) -> None:
    records = read_rows(path, Audit)
    by_id = {a.id: a for a in records}
    items = dataset(split)
    if len(by_id) != len(records) or by_id.keys() != {c.id for c in items}:
        raise ValueError("Review each appeal exactly once")
    version = digest(ROOT / f"{split}.jsonl")
    failed = []
    for c in items:
        a = by_id[c.id]
        if (
            a.dataset_sha256 != version
            or a.task_count != len(c.tasks)
            or not all((a.classification, a.decisions, a.evidence, a.clarification))
        ):
            failed.append(c.id)
    if failed:
        raise ValueError(f"Unresolved appeals: {', '.join(failed)}")
