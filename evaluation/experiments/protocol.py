"""Write-once run artifacts. Only manual/ and review/ are shared with their participants."""

import asyncio
import fcntl
import hashlib
import json
import math
import os
import re
import secrets
import subprocess
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text

from citizen_support.core.config import settings
from citizen_support.database.db import engine
from citizen_support.integrations import budget, cloud
from evaluation.baselines import manual
from evaluation.baselines.chat import GUIDE
from evaluation.dataset import ROOT, Split, dataset, digest, read_rows, validate_audit
from evaluation.experiments.automatic import System, Tariffs, Variant, run_case
from evaluation.experiments.checkpoint import Checkpoint
from evaluation.schema import Case, Mode, Record, Result

# Rubles per case, rounded up from development averages. Not an actual spending cap.
PER_CASE: dict[System, float] = {"chat": 0.06, "agent": 0.10}


def directory(name: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,80}", name):
        raise ValueError("Invalid run name")
    return ROOT / "runs" / name


def save(path: Path, data: object) -> None:
    with path.open("x") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def _line(record: object) -> bytes:
    value = (
        record.model_dump_json()
        if isinstance(record, Record)
        else json.dumps(record, ensure_ascii=False, allow_nan=False)
    )
    return (value + "\n").encode()


def write(path: Path, data: Iterable[object]) -> None:
    with path.open("xb") as f:
        f.writelines(_line(record) for record in data)


def fingerprint() -> str:
    base = ROOT.parents[1]
    result = hashlib.sha256()
    for folder in ("backend/src/citizen_support", "evaluation"):
        for p in sorted((base / folder).rglob("*.py")):
            result.update(str(p.relative_to(base)).encode())
            result.update(p.read_bytes())
    return result.hexdigest()


def manifest(path: Path) -> dict[str, Any]:
    spec = json.loads((path / "run.json").read_text())
    if spec["dataset"] != digest(ROOT / f"{spec['split']}.jsonl"):
        raise ValueError("Dataset changed since preparation")
    return spec


async def snapshot() -> tuple[str, list[dict[str, Any]]]:
    async with engine.connect() as conn:
        async with conn.begin():
            await conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            revision = await conn.scalar(
                text("SELECT revision FROM kb_status WHERE state='ready' AND space=:space"),
                {"space": cloud.embedding_space()},
            )
            if not revision:
                raise ValueError("Knowledge base is not ready")
            chunks = (
                await conn.execute(
                    text("""
                    SELECT d.code, d.version, d.metadata->>'title' AS title,
                           d.metadata->>'url' AS url, c.section, c.excerpt, c.curated,
                           EXISTS (SELECT 1 FROM kb_embedding e
                                   WHERE e.content_hash=c.content_hash AND e.space=:space) AS indexed
                      FROM kb_document d JOIN kb_chunk c USING(version)
                     WHERE d.active ORDER BY d.code,c.source_id
            """),
                    {"space": cloud.embedding_space()},
                )
            ).mappings()
            result = [dict(row) for row in chunks]
    if not result or not all(row.pop("indexed") for row in result):
        raise ValueError("Embedding space differs from the active knowledge base")
    return revision, result


async def prepare(
    path: Path, split: Split, prices: Tariffs | None, *, variant: Variant = "full"
) -> None:
    if variant != "full" and split != "dev":
        raise ValueError("Ablations require development data")
    if prices and any(p < 0 or not math.isfinite(p) for p in prices):
        raise ValueError("Provide three non-negative rates per million tokens")
    cases = dataset(split)
    revision, corpus = await snapshot()
    await asyncio.to_thread(_package, path, split, cases, revision, corpus, prices, variant)


def _generation_settings() -> dict[str, int | str | None]:
    gpt = settings.llm_model == budget.GPT
    return {
        "max_attempts": 1 if settings.cloud_ledger_file else 3,
        "max_output_tokens": budget.MAX_OUTPUT,
        "max_length_repairs": 1 if gpt else 0,
        "reasoning_effort": "low" if gpt else None,
        "repair_reasoning_effort": "low" if gpt else None,
    }


def _package(
    path: Path,
    split: Split,
    cases: list[Case],
    revision: str,
    corpus: list[dict[str, Any]],
    prices: Tariffs | None,
    variant: Variant = "full",
) -> None:
    path.mkdir(parents=True, exist_ok=False)
    packets = path / "manual"
    packets.mkdir()
    write(packets / "corpus.jsonl", corpus)
    save(packets / "schema.json", manual.Submission.model_json_schema())
    (packets / "guide.txt").write_text(
        GUIDE
        + "\nРаботайте самостоятельно, используя только выданные материалы. Запишите длительность каждого шага и активную работу в секундах. Сохраняйте ответ одной строкой JSON на обращение по схеме в schema.json. Не включайте время ожидания уточнения."
    )
    shuffled = list(cases)
    secrets.SystemRandom().shuffle(shuffled)
    write(packets / "questions.jsonl", ({"id": c.id, "user": c.prompt} for c in shuffled))
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], check=False, text=True, capture_output=True
        ).stdout.strip()
    except FileNotFoundError:
        commit = ""
    # Container images exclude the repository. The content digest remains authoritative.
    commit = commit or os.environ.get("APP_REVISION", "")
    save(
        path / "run.json",
        {
            "created": datetime.now(UTC).isoformat(),
            "run_id": secrets.token_hex(16),
            "split": split,
            "variant": variant,
            "dataset": digest(ROOT / f"{split}.jsonl"),
            "source": fingerprint(),
            "git": commit if re.fullmatch(r"[a-f0-9]{7,64}", commit) else None,
            "knowledge": revision,
            "corpus": digest(packets / "corpus.jsonl"),
            "llm": settings.llm_model,
            "embedding": cloud.embedding_space(),
            "step_limit": settings.job_timeout,
            "cloud_timeout": settings.cloud_timeout,
            "prices": prices,
            **_generation_settings(),
            "demo": settings.demo,
        },
    )


def check_control(
    path: Path,
    spec: dict[str, Any],
    *,
    require_manual: bool = False,
    modes: list[Mode] | None = None,
) -> None:
    """Apply the same holdout restrictions to CLI and workspace file exchange."""
    if spec["split"] != "control":
        return
    if spec.get("variant") != "full":
        raise ValueError("Control requires a frozen full system")
    validate_audit("control", path / "audit.jsonl")
    if modes is not None and (len(modes) != 3 or set(modes) != {"manual", "chat", "agent"}):
        raise ValueError("Control requires all three modes")
    if require_manual or modes is not None:
        ids = {c.id for c in dataset("control")}
        for mode in modes or ["manual"]:
            rows = read_rows(path / f"{mode}.jsonl", Result)
            if (
                len(rows) != len(ids)
                or {r.id for r in rows} != ids
                or (mode == "manual" and any(r.error == "missing" or not r.turns for r in rows))
            ):
                raise ValueError(f"Complete the {mode} arm before control")


def estimate(mode: System, total: int) -> float:
    return round(PER_CASE[mode] * total, 2)


def check_control_budget(path: Path, mode: System, limit_rub: float | None) -> None:
    """Check the selected arm and the estimated cost of all outstanding arms."""
    if manifest(path)["split"] != "control":
        return
    ledger = settings.cloud_ledger_file
    if ledger is None or limit_rub is None or not math.isfinite(limit_rub):
        raise ValueError("Для контроля укажите отдельный бюджет.")
    if any((path / f"{m}.partial").exists() for m in PER_CASE):
        raise ValueError("Контрольный прогон был прерван. Перед новым запуском разберите сбой.")
    total = len(dataset("control"))
    remaining = (budget.LIMIT - budget.held(ledger)) / budget.NANO
    pending = sum(estimate(m, total) for m in PER_CASE if not (path / f"{m}.jsonl").is_file())
    if remaining < pending + 3 or not estimate(mode, total) + 3 <= limit_rub <= remaining:
        raise ValueError("Для контроля нужен бюджет на оставшиеся режимы и 3 ₽ на резервирование.")


def check_configuration(path: Path, spec: dict[str, Any]) -> None:
    if settings.demo or spec["demo"]:
        raise ValueError("Automatic experiments require real keys and an indexed Cloud.ru corpus")
    if (
        spec["source"] != fingerprint()
        or spec["llm"] != settings.llm_model
        or spec["embedding"] != cloud.embedding_space()
        or spec["cloud_timeout"] != settings.cloud_timeout
        or spec["step_limit"] != settings.job_timeout
        or any(spec.get(key) != value for key, value in _generation_settings().items())
    ):
        raise ValueError("Code or model configuration changed")
    if settings.cloud_ledger_file and (
        spec["prices"] != list(budget.TARIFFS)
        or settings.llm_model != budget.GPT
        or settings.embedding_model != budget.QWEN
    ):
        raise ValueError("Rates or models differ from the ledger")
    if (path / "key.json").exists():
        raise ValueError("Experiment already blinded")
    if spec["split"] == "control" and not settings.cloud_ledger_file:
        raise ValueError("Control requires an explicit budget")
    check_control(path, spec, require_manual=True)


def _checkpoint(path: Path, mode: System, spec: dict[str, Any]) -> Checkpoint | None:
    ledger = settings.cloud_ledger_file
    if not ledger or spec["split"] != "dev":
        return None
    if not spec.get("run_id"):
        raise ValueError("Missing run identifier")
    return Checkpoint(path, mode, ledger, spec["run_id"])


def resume_point(path: Path, mode: System) -> int:
    spec = manifest(path)
    if spec["split"] != "dev" or (path / f"{mode}.jsonl").exists():
        raise ValueError("Only interrupted development runs can resume")
    check_configuration(path, spec)
    checkpoint = _checkpoint(path, mode, spec)
    if not checkpoint or digest(path / "manual" / "corpus.jsonl") != spec["corpus"]:
        raise ValueError("Missing ledger or invalid reference corpus")
    return checkpoint.verify(dataset("dev"))


async def _verify_knowledge(spec: dict[str, Any]) -> None:
    revision, corpus = await snapshot()
    fingerprint = hashlib.sha256()
    for row in corpus:
        fingerprint.update(_line(row))
    if revision != spec["knowledge"] or fingerprint.hexdigest() != spec["corpus"]:
        raise ValueError("Knowledge base revision or corpus changed. Discard this run.")


async def automatic(
    path: Path,
    mode: System,
    *,
    limit_rub: float | None = None,
    resume: bool = False,
    processed: int | None = None,
    publish: Callable[[Path, Path], None] | None = None,
) -> None:
    # Also serialize independent CLI processes. A launch lock in the browser service
    # alone cannot protect an experiment shared between multiple clients.
    with (path / "run.json").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        await _execute(path, mode, limit_rub, resume, processed, publish)


async def _execute(
    path: Path,
    mode: System,
    limit_rub: float | None,
    resume: bool,
    processed: int | None,
    publish: Callable[[Path, Path], None] | None,
) -> None:
    spec = manifest(path)
    if resume and (spec["split"] != "dev" or limit_rub is None):
        raise ValueError("Resuming requires dev and a new spending limit")
    check_configuration(path, spec)
    check_control_budget(path, mode, limit_rub)
    variant = spec.get("variant", "full")
    if variant != "full" and mode != "agent":
        raise ValueError("Ablations only apply to the agent")
    await _verify_knowledge(spec)
    target = path / f"{mode}.jsonl"
    if target.exists():
        raise FileExistsError(target)
    pending = path / f"{mode}.partial"
    ledger = settings.cloud_ledger_file
    if limit_rub is not None and (ledger is None or not math.isfinite(limit_rub)):
        raise ValueError("A spending limit requires a ledger and a finite amount")
    cap = budget.allowance(ledger, limit_rub) if ledger and limit_rub is not None else nullcontext()
    cases = dataset(spec["split"])
    checkpoint = _checkpoint(path, mode, spec)
    if digest(path / "manual" / "corpus.jsonl") != spec["corpus"]:
        raise ValueError("Reference corpus changed")
    with cap, pending.open("r+b" if resume else "xb") as output:
        start = 0
        if resume:
            if not checkpoint:
                raise ValueError("Missing ledger")
            start = checkpoint.verify(cases)
            if processed is not None and processed != start:
                raise ValueError("Progress changed after confirmation")
            output.seek(0, os.SEEK_END)
        elif checkpoint:
            checkpoint.initialize()
        for i in range(start, len(cases)):
            case = cases[i]
            if checkpoint:
                checkpoint.start(i)
            result = await run_case(case, mode, spec["step_limit"], spec["prices"], variant=variant)
            if result.id != case.id:
                raise ValueError("Unexpected result ID")
            data = _line(result)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
            if checkpoint:
                if result.cost_rub is None or i + 1 == len(cases):
                    await _verify_knowledge(spec)
                checkpoint.complete(i, data)
            if settings.cloud_ledger_file and result.cost_rub is None:
                raise ValueError("Missing usage or refused reservation. Run left incomplete")
    if not checkpoint:
        await _verify_knowledge(spec)
    if manifest(path) != spec or (path / "key.json").exists():
        raise ValueError("Experiment changed during processing")
    if checkpoint and checkpoint.verify(cases) != len(cases):
        raise ValueError("Incomplete results cannot be published")
    if publish is None:
        pending.rename(target)
    else:
        publish(pending, target)


def import_human(path: Path, input_file: Path, *, preview: bool) -> list[dict[str, str]]:
    spec = manifest(path)
    check_control(path, spec)
    if digest(path / "manual" / "corpus.jsonl") != spec["corpus"]:
        raise ValueError("Manual reference corpus changed")
    cases: list[Case] = dataset(spec["split"])
    rows, pending = manual.collect(cases, input_file)
    if preview:
        return pending
    if pending:
        raise ValueError("Not all submitted clarifications are complete. Run manual-next.")
    if spec["split"] == "control" and any(not row.turns for row in rows):
        raise ValueError("Complete the manual arm before control")
    write(path / "manual.jsonl", rows)
    return []
