"""Seal and export participant rounds through the same protocol as the CLI."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field

from citizen_support.core.privacy import mask
from evaluation.baselines.manual import Submission
from evaluation.dataset import Audit, read_rows, validate_audit
from evaluation.experiments import protocol, review
from evaluation.schema import Mode, Result, Review, Turn

from . import store
from .charts import charts
from .runs import Input, Stage, check_stage, describe
from .store import Data, Role, connection, coordinator, name_path, register, require_audit, verify

router = APIRouter(prefix="/runs/{run}", dependencies=[Depends(coordinator)])
_INPUT: dict[str, Role] = {
    "audit.jsonl": "audit",
    "submissions.jsonl": "manual",
    "ratings.jsonl": "review",
}


class Modes(Input):
    modes: list[Mode] = Field(min_length=1, max_length=3)


class Import(Input):
    file: Literal["submissions.jsonl", "audit.jsonl", "ratings.jsonl"]
    content: str = Field(max_length=8_000_000)


@contextmanager
def _staged(db: sqlite3.Connection, path: Path) -> Iterator[Path]:
    """Build exports in private staging. Never expose partially validated imports."""
    with TemporaryDirectory(dir=store.ROOT) as folder:
        temp = Path(folder)
        for file in (
            "run.json",
            "manual/corpus.jsonl",
            "audit.jsonl",
            "manual.jsonl",
            "agent.jsonl",
            "chat.jsonl",
            "key.json",
        ):
            if (path / file).is_file():
                (temp / file).parent.mkdir(exist_ok=True)
                (temp / file).hardlink_to(path / file)
        yield temp
        created = []
        try:
            for src in temp.rglob("*"):
                if not src.is_file():
                    continue
                dest = path / src.relative_to(temp)
                if dest.exists() and dest.samefile(src):
                    continue
                dest.parent.mkdir(exist_ok=True)
                dest.hardlink_to(src)
                created.append(str(src.relative_to(temp)))
            register(db, path, *created)
        except Exception:
            for name in created:
                (path / name).unlink()
            raise


def _manual(temp: Path) -> None:
    protocol.import_human(temp, temp / "submissions.jsonl", preview=False)
    for result in read_rows(temp / "manual.jsonl", Result):
        if result.error == "missing":
            raise HTTPException(422, "Получены не все обращения. Укажите причины пропусков.")
        if any((turn.operator_seconds or 0) > turn.seconds for turn in result.turns):
            raise HTTPException(422, "Активное время превышает длительность шага")
    # Keep only sanitized dialogue in the re-importable submission file.
    (temp / "submissions.jsonl").unlink()
    protocol.write(
        temp / "submissions.jsonl",
        (
            dict(id=r.id, error=r.error, turns=[_human_turn(t) for t in r.turns])
            for r in read_rows(temp / "manual.jsonl", Result)
        ),
    )


def _human_turn(turn: Turn) -> Data:
    return turn.model_dump(exclude={"tasks": {"__all__": {"retrieved"}}})


def _report(temp: Path) -> None:
    report = review.report(temp, temp / "ratings.jsonl")
    protocol.save(temp / "report.json", report)
    charts(temp, report["metrics"])


def _members(db: sqlite3.Connection, run: str, role: Role) -> list[sqlite3.Row]:
    return db.execute(
        """
        SELECT * FROM assignments WHERE run=? AND role=? ORDER BY rowid
    """,
        (run, role),
    ).fetchall()


@router.post("/seal")
def seal(run: str, body: Stage) -> Data:
    path = name_path(run)
    role = body.role
    with connection(write=True) as db:
        spec = verify(db, path)
        check_stage(path, spec, role)
        members = _members(db, run, role)
        if not members or any(not row["result"] for row in members):
            raise HTTPException(409, "Нужны все ответы. Проверьте назначения и спорные задания.")
        with _staged(db, path) as temp:
            if role == "manual":
                protocol.write(
                    temp / "submissions.jsonl",
                    (
                        dict(
                            id=row["item"],
                            turns=[
                                _human_turn(Turn.model_validate(t))
                                for t in json.loads(row["result"])
                            ],
                        )
                        for row in members
                    ),
                )
                _manual(temp)
                protocol.write(
                    temp / "timing.jsonl",
                    (
                        dict(row)
                        for row in db.execute(
                            "SELECT item,owner,turn,event,at,active FROM timing WHERE run=? ORDER BY rowid",
                            (run,),
                        )
                    ),
                )
            elif role == "audit":
                protocol.write(temp / "audit.jsonl", (json.loads(row["result"]) for row in members))
                validate_audit(spec["split"], temp / "audit.jsonl")
            else:
                protocol.write(
                    temp / "ratings.jsonl", (json.loads(row["result"])["review"] for row in members)
                )
                protocol.write(
                    temp / "checks.jsonl",
                    (
                        dict(
                            blind_id=row["item"],
                            reviewer=row["owner"],
                            details=json.loads(row["result"])["details"],
                            first_reviewer=row["first_owner"],
                            first=json.loads(row["previous"])["details"]
                            if row["previous"]
                            else None,
                        )
                        for row in members
                    ),
                )
                _report(temp)
        return describe(db, path)


@router.post("/blind")
def blind(run: str, body: Modes) -> Data:
    path = name_path(run)
    with store.launch_lock(), connection(write=True) as db:
        spec = verify(db, path)
        require_audit(path, spec)
        if (path / "key.json").exists():
            raise HTTPException(409, "Слепая проверка уже подготовлена")
        if len(set(body.modes)) != len(body.modes):
            raise HTTPException(422, "Укажите каждый режим один раз")
        if spec["split"] == "control" and len(body.modes) != 3:
            raise HTTPException(409, "Для контроля нужны все три режима")
        if not all((path / f"{mode}.jsonl").is_file() for mode in body.modes):
            raise HTTPException(409, "Сначала завершите выбранные режимы")
        with _staged(db, path) as temp:
            review.blind(temp, body.modes)
            if not (temp / "review/items.jsonl").stat().st_size:
                raise HTTPException(422, "Выбранные режимы не содержат ответов для проверки")
        return describe(db, path)


def _clean_rating(rating: Review) -> Review:
    for pair in rating.matches:
        if pair.notes:
            pair.notes = mask(pair.notes)
    return rating


@router.post("/import")
def import_result(run: str, body: Import) -> Data:
    path = name_path(run)
    role = _INPUT[body.file]
    with connection(write=True) as db:
        spec = verify(db, path)
        check_stage(path, spec, role)
        if _members(db, run, role):
            raise HTTPException(409, "Для этой роли уже выданы задания. Импорт недоступен.")
        with _staged(db, path) as temp:
            raw = temp / "input"
            raw.write_text(body.content.lstrip("\ufeff"))
            if role == "manual":
                protocol.write(temp / body.file, read_rows(raw, Submission))
                _manual(temp)
            elif role == "audit":
                audits = read_rows(raw, Audit)
                for audit in audits:
                    audit.reviewer = mask(audit.reviewer)
                    if audit.notes:
                        audit.notes = mask(audit.notes)
                protocol.write(temp / body.file, audits)
                validate_audit(spec["split"], temp / body.file)
            else:
                protocol.write(
                    temp / body.file, (_clean_rating(row) for row in read_rows(raw, Review))
                )
                _report(temp)
            raw.unlink()
        return describe(db, path)


@router.get("/export/{file}")
def export(run: str, file: str) -> Response:
    path = name_path(run)
    with connection() as db:
        spec = verify(db, path)
        if file == "unresolved.jsonl":
            rows = [
                Audit.model_validate_json(row["result"])
                for row in _members(db, run, "audit")
                if row["result"]
            ]
            content = "".join(
                a.model_dump_json() + "\n"
                for a in rows
                if not all((a.classification, a.evidence, a.decisions, a.clarification))
            ).encode()
        elif file in store.downloads(path, spec):
            if file not in {"run.json", "audit.jsonl"}:
                require_audit(path, spec)
            content = (path / file).read_bytes()
        else:
            raise HTTPException(404, "Файл недоступен")
    return Response(
        content,
        media_type={
            "json": "application/json",
            "csv": "text/csv",
            "svg": "image/svg+xml",
        }.get(file.split(".")[-1], "application/x-ndjson"),
        headers={"Content-Disposition": f'attachment; filename="{file}"'},
    )
