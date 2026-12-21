"""Coordinator operations. All participant work is assigned server-side."""

import secrets
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from citizen_support.core.privacy import mask
from citizen_support.integrations import budget
from evaluation.dataset import Split
from evaluation.experiments import protocol

from . import store
from .store import (
    Data,
    Role,
    connection,
    coordinator,
    jsonl,
    name_path,
    register,
    require_audit,
    verify,
)

router = APIRouter(prefix="/runs", dependencies=[Depends(coordinator)])
type Alias = Annotated[str, Field(pattern=r"^[a-zA-Zа-яА-ЯёЁ0-9][a-zA-Zа-яА-ЯёЁ0-9 _-]{0,39}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class NewRun(Input):
    name: str
    split: Split


class Stage(Input):
    role: Role


class NewMember(Stage):
    name: Alias


class Member(Input):
    name: Alias


def describe(db: sqlite3.Connection, path: Path) -> Data:
    spec = verify(db, path)
    rows = db.execute(
        """
        SELECT a.name,a.role,a.revoked,count(t.item) total,count(t.result) done
        FROM accounts a LEFT JOIN assignments t
        ON t.run=a.run AND t.role=a.role AND t.owner=a.name
        WHERE a.run=? GROUP BY a.name ORDER BY a.rowid
    """,
        (path.name,),
    )
    counts = db.execute(
        """
        SELECT count(first_owner) FILTER(WHERE result IS NULL) disputed,
               count(*) FILTER(WHERE role='audit' AND result IS NOT NULL AND
                   (NOT json_extract(result,'$.classification') OR NOT json_extract(result,'$.decisions')
                    OR NOT json_extract(result,'$.evidence') OR NOT json_extract(result,'$.clarification'))) invalid
        FROM assignments WHERE run=?
    """,
        (path.name,),
    ).fetchone()
    ready = [
        mode for mode in ("manual", "agent", "chat", "audit") if (path / f"{mode}.jsonl").is_file()
    ]
    if (path / "review" / "items.jsonl").is_file():
        ready.append("blind")
    if (path / "report.json").is_file():
        ready.append("report")
    return dict(
        name=path.name,
        split=spec["split"],
        spec=spec,
        ready=ready,
        total=db.execute("SELECT total FROM runs WHERE name=?", (path.name,)).fetchone()[0],
        participants=[dict(dict(row), revoked=bool(row["revoked"])) for row in rows],
        disputed=counts["disputed"],
        invalid_audits=counts["invalid"],
    )


@router.get("")
def runs() -> list[Data]:
    with connection() as db:
        return [
            describe(db, name_path(row[0]))
            for row in db.execute("SELECT name FROM runs ORDER BY rowid DESC")
        ]


@router.post("")
async def create(body: NewRun) -> Data:
    path = name_path(body.name)
    prices = budget.RATES
    with TemporaryDirectory(dir=store.ROOT) as folder:
        temp = Path(folder) / "build"
        await protocol.prepare(
            temp,
            body.split,
            (
                prices["prompt"] / 1000,
                prices["completion"] / 1000,
                prices["embedding"] / 1000,
            ),
        )
        with connection(write=True) as db:
            if path.exists():
                raise HTTPException(409, "Это имя эксперимента уже занято")
            questions = jsonl(temp / "manual" / "questions.jsonl")
            db.execute("INSERT INTO runs VALUES (?,?)", (path.name, len(questions)))
            temp.rename(path)
            register(db, path, "run.json", "manual/corpus.jsonl", "manual/questions.jsonl")
            return describe(db, path)


@router.post("/{run}/participants")
def invite(run: str, body: NewMember) -> dict[str, str]:
    with connection(write=True) as db:
        verify(db, name_path(run))
        if mask(body.name) != body.name:
            raise HTTPException(422, "Укажите псевдоним без персональных данных")
        # A participant may not review a case after seeing its answers in another role.
        for row in db.execute("SELECT run,name,role FROM accounts"):
            if row["name"].casefold() == body.name.casefold():
                if row["role"] != body.role or row["run"] == run:
                    raise HTTPException(409, "Псевдоним уже занят или использован для другой роли")
        password = secrets.token_urlsafe(32)
        db.execute(
            "INSERT INTO accounts(run,name,role,secret) VALUES(?,?,?,?)",
            (run, body.name, body.role, store.token_hash(password)),
        )
    return {"password": password}


@router.post("/{run}/revoke")
def revoke(run: str, body: Member) -> Data:
    with connection(write=True) as db:
        owner = (run, body.name)
        if not db.execute(
            "UPDATE accounts SET revoked=1 WHERE run=? AND name=? AND revoked=0", owner
        ).rowcount:
            raise HTTPException(404, "Участник не найден")
        db.execute("DELETE FROM sessions WHERE run=? AND name=?", owner)
        # Reassign unfinished items from scratch. Never show another person's drafts.
        db.execute(
            """
            UPDATE assignments SET owner=NULL,ticket=NULL,opened=NULL,last=NULL,
                active=0,turns='[]',draft=NULL,paused=0
            WHERE run=? AND owner=? AND result IS NULL
        """,
            owner,
        )
        return describe(db, name_path(run))


def check_stage(path: Path, spec: Data, role: Role) -> None:
    if role != "audit":
        require_audit(path, spec)
    if role == "review" and not (path / "review" / "items.jsonl").exists():
        raise HTTPException(409, "Сначала сформируйте слепую проверку")
    if (path / ("report.json" if role == "review" else f"{role}.jsonl")).is_file():
        raise HTTPException(409, "Результаты уже зафиксированы")


@router.post("/{run}/assign")
def assign(run: str, body: Stage) -> Data:
    path = name_path(run)
    role = body.role
    with connection(write=True) as db:
        check_stage(path, verify(db, path), role)
        params = (run, role)
        weights = {
            row[0]: row[1]
            for row in db.execute(
                """
            SELECT a.name,count(t.item) FROM accounts a LEFT JOIN assignments t
            ON a.name=t.owner AND a.run=t.run AND a.role=t.role
            WHERE a.run=? AND a.role=? AND NOT a.revoked GROUP BY a.name
        """,
                params,
            )
        }
        if not weights:
            raise HTTPException(409, "Сначала добавьте участников этой роли")
        review = role == "review"
        records = jsonl(path / ("review/items.jsonl" if review else "manual/questions.jsonl"))
        db.executemany(
            "INSERT OR IGNORE INTO assignments(run,role,item) VALUES(?,?,?)",
            [(run, role, item["blind_id" if review else "id"]) for item in records],
        )
        count = 0
        for row in db.execute(
            """
            SELECT item,first_owner FROM assignments
            WHERE run=? AND role=? AND owner IS NULL AND result IS NULL ORDER BY rowid
        """,
            params,
        ).fetchall():
            available = [n for n in weights if n != row["first_owner"]]
            if not available:
                continue
            name = min(available, key=lambda n: weights[n])
            db.execute(
                "UPDATE assignments SET owner=? WHERE run=? AND role=? AND item=?",
                (name, run, role, row["item"]),
            )
            weights[name] += 1
            count += 1
        if not count:
            raise HTTPException(409, "Нет свободных заданий. Для спора нужен второй проверяющий")
        return describe(db, path)
