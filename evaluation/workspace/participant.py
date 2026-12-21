"""One assigned item per session. References are projected by role on the server."""

import json
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import Field

from citizen_support.agent.policy import DOCUMENTS
from citizen_support.core.privacy import mask
from citizen_support.core.schemas import ROUTES
from evaluation.baselines.chat import GUIDE
from evaluation.dataset import Audit, dataset
from evaluation.experiments.dialogue import clean, next_reply, safe_source
from evaluation.schema import Answer, Case, Match, Review, Turn

from .runs import Input
from .store import Data, Identity, Participant, connection, jsonl, name_path, require_audit, verify

router = APIRouter()
IDLE_LIMIT = 20.0


class Save(Input):
    id: str
    draft: Data
    paused: bool


class ManualInput(Input):
    id: str
    tasks: list[Answer] = Field(min_length=1, max_length=8)


class AuditInput(Input):
    id: str
    classification: bool
    decisions: bool
    evidence: bool
    clarification: bool
    notes: str | None = None


class Verdict(Match):
    complete: bool
    classification: bool
    handoff: bool


class RatingInput(Input):
    id: str
    matches: list[Verdict]
    solved: bool
    useful_turn: int | None
    specialist_seconds: float | None
    notes: str | None = None
    disputed: bool


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _redact(v) for key, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    if isinstance(value, str):
        return safe_source(value) if value.startswith("https://") else mask(value)
    return value


def _validated(db: sqlite3.Connection, user: Identity) -> tuple[Path, Data]:
    if not db.execute(
        "SELECT 1 FROM accounts WHERE run=? AND name=? AND revoked=0", (user.run, user.name)
    ).fetchone():
        raise HTTPException(403, "Доступ отозван")
    path = name_path(user.run)
    spec = verify(db, path)
    if user.role != "audit":
        require_audit(path, spec)
    return path, spec


@router.get("/materials")
def materials(user: Participant) -> Data:
    with connection() as db:
        path, _ = _validated(db, user)
        return {
            "documents": jsonl(path / "manual" / "corpus.jsonl"),
            "guide": (
                GUIDE.split("\n{", 1)[0]
                .replace("до двух раундов на задачу", "до двух раундов на обращение")
                .replace("номер task_id", "номер")
                .replace("исходный task_id", "исходный номер задачи")
                .replace("передачи либо null", "передачи при её наличии")
            ),
            "routes": {
                key: dict(subcategories=list(labels), recipient=ROUTES[key])
                for key, labels in DOCUMENTS.items()
            },
        }


def _row(db: sqlite3.Connection, user: Identity) -> sqlite3.Row | None:
    return db.execute(
        """
        SELECT * FROM assignments WHERE run=? AND role=? AND owner=? AND result IS NULL
        ORDER BY ticket IS NULL,rowid LIMIT 1
        """,
        (user.run, user.role, user.name),
    ).fetchone()


def _owned(db: sqlite3.Connection, user: Identity, ticket: str) -> sqlite3.Row:
    row = _row(db, user)
    if not row or row["ticket"] != ticket:
        raise HTTPException(409, "Это задание уже сохранено или недоступно. Обновите страницу.")
    return row


def _case(spec: Data, row: sqlite3.Row) -> Case:
    return next(c for c in dataset(spec["split"]) if c.id == row["item"])


def _blind(path: Path, row: sqlite3.Row) -> Data:
    return next(r for r in jsonl(path / "review" / "items.jsonl") if r["blind_id"] == row["item"])


def _turns(row: sqlite3.Row) -> list[Turn]:
    return [Turn.model_validate(t) for t in json.loads(row["turns"])]


def _status(db: sqlite3.Connection, user: Identity, path: Path, spec: Data) -> Data:
    counts = db.execute(
        "SELECT count(*) total,count(result) done FROM assignments WHERE run=? AND owner=?",
        (user.run, user.name),
    ).fetchone()
    row = _row(db, user)
    current: Data | None = None
    if row and row["ticket"]:
        current = dict(
            id=row["ticket"],
            draft=json.loads(row["draft"]) if row["draft"] else None,
            paused=bool(row["paused"]),
            active=row["active"],
            dispute=bool(row["first_owner"]),
            turns=[],
        )
        if user.role == "review":
            blinded = _blind(path, row)
            current.update(reference=blinded["reference"], turns=blinded["turns"])
        elif user.role == "audit":
            current["reference"] = _case(spec, row).model_dump()
        else:
            turns = _turns(row)
            current.update(
                user=next_reply(_case(spec, row), turns),
                turns=[
                    {
                        "user": turn.user,
                        "tasks": [t.model_dump(exclude={"retrieved"}) for t in turn.tasks],
                    }
                    for turn in turns
                ],
            )
    return dict(counts, current=current)


@router.get("/work")
def work(user: Participant) -> Data:
    with connection() as db:
        return _status(db, user, *_validated(db, user))


def _event(db: sqlite3.Connection, row: sqlite3.Row, event: str, now: float, active: float) -> None:
    if row["role"] == "manual":
        db.execute(
            "INSERT INTO timing VALUES(?,?,?,?,?,?,?)",
            (row["run"], row["item"], row["owner"], len(_turns(row)) + 1, event, now, active),
        )


def _open(db: sqlite3.Connection, row: sqlite3.Row, now: float) -> None:
    db.execute(
        """
        UPDATE assignments SET ticket=?, opened=?,last=?,active=0,paused=0,draft=NULL
        WHERE run=? AND role=? AND item=?
    """,
        (secrets.token_urlsafe(24), now, now, row["run"], row["role"], row["item"]),
    )
    if row["turns"] != "[]":
        _event(db, row, "clarification_received", now, 0)
    _event(db, row, "open", now, 0)


def _tick(db: sqlite3.Connection, row: sqlite3.Row, now: float, event: str) -> tuple[float, float]:
    elapsed = max(0.0, now - row["last"])
    active = 0.0 if row["paused"] else min(elapsed, IDLE_LIMIT)
    opened = row["opened"] + (elapsed if row["paused"] else 0)
    total = row["active"] + active
    _event(db, row, event, now, active)
    db.execute(
        "UPDATE assignments SET active=?,last=?,opened=?,paused=? WHERE ticket=?",
        (total, now, opened, event == "pause", row["ticket"]),
    )
    return max(total, now - opened), total


@router.post("/next")
def start(user: Participant) -> Data:
    with connection(write=True) as db:
        path, spec = _validated(db, user)
        if row := _row(db, user):
            if not row["ticket"]:
                _open(db, row, time.time())
            elif row["paused"]:
                _tick(db, row, time.time(), "resume")
        return _status(db, user, path, spec)


@router.post("/save")
def save(user: Participant, body: Save) -> Data:
    if len(json.dumps(body.draft, ensure_ascii=False, allow_nan=False).encode()) > 65536:
        raise HTTPException(413, "Черновик слишком большой")
    with connection(write=True) as db:
        _validated(db, user)
        row = _owned(db, user, body.id)
        if row["paused"] and not body.paused:
            raise HTTPException(409, "Возобновите задание перед сохранением")
        _, active = _tick(db, row, time.time(), "pause" if body.paused else "activity")
        db.execute(
            "UPDATE assignments SET draft=? WHERE ticket=?",
            (json.dumps(_redact(body.draft), ensure_ascii=False), body.id),
        )
        return {"active": active}


def _manual(db: sqlite3.Connection, row: sqlite3.Row, body: ManualInput, spec: Data) -> None:
    case = _case(spec, row)
    turns = _turns(row)
    user = next_reply(case, turns)
    if not user:
        raise HTTPException(409, "Реплики завершены")
    if len(turns) >= 2 and any(t.decision == "CLARIFY" for t in body.tasks):
        raise HTTPException(422, "Лимит уточнений исчерпан")
    if turns and not {t.task_id for t in turns[-1].tasks} <= {t.task_id for t in body.tasks}:
        raise HTTPException(422, "Сохраните все задачи и их номера с прошлого шага")
    for t in body.tasks:
        if t.subcategory not in DOCUMENTS[t.category]:
            raise HTTPException(422, "Проверьте подтему")
        if (
            t.decision == "ANSWER"
            and not t.sources
            or any(not safe_source(s).startswith("https://") for s in t.sources)
        ):
            raise HTTPException(422, "Для ответа укажите официальные ссылки ФНС")
    now = time.time()
    seconds, active = _tick(db, row, now, "finish")
    turns.append(
        Turn(
            user=user,
            tasks=[clean(t) for t in body.tasks],
            seconds=seconds,
            operator_seconds=active,
        )
    )
    payload = json.dumps([t.model_dump() for t in turns], ensure_ascii=False)
    if next_reply(case, turns) is not None:
        _event(db, row, "clarification_requested", now, 0)
        db.execute("UPDATE assignments SET turns=? WHERE ticket=?", (payload, body.id))
        # Change the opaque ticket on every turn, so retries cannot submit twice.
        _open(db, _owned(db, Identity(row["owner"], row["run"], row["role"]), body.id), time.time())
    else:
        db.execute(
            "UPDATE assignments SET turns=?,result=?,draft=NULL WHERE ticket=?",
            (payload, payload, body.id),
        )


def _audit(row: sqlite3.Row, body: AuditInput, spec: Data) -> Data:
    if (
        not all((body.classification, body.decisions, body.evidence, body.clarification))
        and not body.notes
    ):
        raise HTTPException(422, "Поясните замечание к разметке")
    return Audit(
        id=row["item"],
        reviewer=row["owner"],
        dataset_sha256=spec["dataset"],
        task_count=len(_case(spec, row).tasks),
        classification=body.classification,
        decisions=body.decisions,
        evidence=body.evidence,
        clarification=body.clarification,
        notes=mask(body.notes) if body.notes else None,
    ).model_dump()


def _rating(path: Path, row: sqlite3.Row, body: RatingInput) -> Data:
    if body.disputed and (row["first_owner"] or not body.notes):
        raise HTTPException(422, "Для спора оставьте пояснение. Повторный спор недоступен.")
    item = _blind(path, row)
    matches = []
    ids = {t["task_id"] for turn in item["turns"] for t in turn["tasks"]}
    if body.useful_turn and body.useful_turn > len(item["turns"]):
        raise HTTPException(422, "Укажите существующий шаг")
    for pair in body.matches:
        if pair.goal > len(item["reference"]["tasks"]) or pair.task_id not in ids:
            raise HTTPException(422, "Проверьте соответствие задач")
        matches.append(
            Match(
                goal=pair.goal,
                task_id=pair.task_id,
                correct=pair.correct and pair.handoff,
                complete=pair.complete,
                supported=pair.supported,
                understandable=pair.understandable,
                notes=mask(pair.notes) if pair.notes else None,
            )
        )
    review = Review(
        blind_id=row["item"],
        matches=matches,
        solved=body.solved,
        useful_turn=body.useful_turn,
        specialist_seconds=body.specialist_seconds,
    )
    return {"review": review.model_dump(), "details": _redact(body.model_dump(exclude={"id"}))}


@router.post("/submit")
def submit(user: Participant, body: ManualInput | AuditInput | RatingInput) -> Data:
    with connection(write=True) as db:
        path, spec = _validated(db, user)
        row = _owned(db, user, body.id)
        if row["paused"]:
            raise HTTPException(409, "Задание на паузе")
        if user.role == "manual" and isinstance(body, ManualInput):
            _manual(db, row, body, spec)
        elif user.role == "audit" and isinstance(body, AuditInput):
            db.execute(
                "UPDATE assignments SET result=?,draft=NULL WHERE ticket=?",
                (json.dumps(_audit(row, body, spec)), body.id),
            )
        elif user.role == "review" and isinstance(body, RatingInput):
            rating = json.dumps(_rating(path, row, body))
            if body.disputed:
                db.execute(
                    """
                    UPDATE assignments SET previous=?,first_owner=owner,owner=NULL,ticket=NULL,
                      draft=NULL,opened=NULL,last=NULL,active=0 WHERE ticket=?
                """,
                    (rating, body.id),
                )
            else:
                db.execute(
                    "UPDATE assignments SET result=?,draft=NULL WHERE ticket=?", (rating, body.id)
                )
        else:
            raise HTTPException(403, "Неверная роль")
        return _status(db, user, path, spec)
