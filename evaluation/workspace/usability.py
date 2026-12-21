"""Anonymous observations from usability sessions, separate from model evaluation."""

import csv
import io
import sqlite3
from statistics import mean
from typing import Literal, Self

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field, model_validator

from .runs import Input
from .store import Data, connection, coordinator

router = APIRouter(dependencies=[Depends(coordinator)])
TASKS = {
    "citizen": ("ask", "source", "clarify", "call", "keyboard", "history"),
    "operator": ("locate", "verify", "reply", "keyboard", "history"),
}


class Observation(Input):
    # No participant names, free text, message IDs, timestamps or case references.
    session: str = Field(pattern=r"^S-[A-F0-9]{8}$")
    role: Literal["citizen", "operator"]
    device: Literal["desktop", "mobile"]
    task: str
    outcome: Literal["success", "assisted", "failed"]
    seconds: float = Field(gt=0, le=86400, allow_inf_nan=False)
    ease: int | None = Field(ge=1, le=5)

    @model_validator(mode="after")
    def check_task(self) -> Self:
        if self.task not in TASKS[self.role]:
            raise ValueError("Unexpected task for this role")
        return self


class Import(Input):
    content: str = Field(max_length=1_000_000)


FIELDS = tuple(Observation.model_fields)


def _records(db: sqlite3.Connection) -> list[Observation]:
    return [
        Observation.model_validate(dict(row))
        for row in db.execute("SELECT * FROM usability ORDER BY rowid")
    ]


def _stats(rows: list[Observation]) -> Data:
    ratings = [r.ease for r in rows if r.ease is not None]
    successes = sum(r.outcome == "success" for r in rows)
    return dict(
        n=len(rows),
        sessions=len({r.session for r in rows}),
        successes=successes,
        success_rate=successes / len(rows) if rows else None,
        mean_seconds=mean(r.seconds for r in rows) if rows else None,
        mean_ease=mean(ratings) if ratings else None,
        rated=len(ratings),
    )


def _summary(rows: list[Observation]) -> Data:
    groups: dict[str, list[Observation]] = {
        label: [] for label in (*TASKS, "desktop", "mobile", *TASKS["citizen"], *TASKS["operator"])
    }
    for row in rows:
        for label in (row.role, row.device, row.task):
            groups[label].append(row)
    return dict(
        observations=rows,
        all=_stats(rows),
        groups={label: _stats(subset) for label, subset in groups.items()},
    )


def _append(batch: list[Observation]) -> Data:
    if not batch:
        raise HTTPException(422, "В файле нет наблюдений")
    with connection(write=True) as db:
        rows = _records(db)
        sessions = {r.session: (r.role, r.device) for r in rows}
        for row in batch:
            if sessions.setdefault(row.session, (row.role, row.device)) != (row.role, row.device):
                raise HTTPException(409, "При смене роли или устройства начните новую сессию")
        try:
            db.executemany(
                "INSERT INTO usability(session,role,device,task,outcome,seconds,ease) "
                "VALUES(:session,:role,:device,:task,:outcome,:seconds,:ease)",
                [r.model_dump() for r in batch],
            )
        except sqlite3.IntegrityError:
            raise HTTPException(409, "В этой сессии задание уже записано") from None
    return _summary(rows + batch)


@router.get("/usability")
def summary() -> Data:
    with connection() as db:
        return _summary(_records(db))


@router.post("/usability")
def record(body: Observation) -> Data:
    return _append([body])


@router.post("/usability/import")
def import_csv(body: Import) -> Data:
    reader = csv.reader(io.StringIO(body.content.lstrip("\ufeff"), newline=""), strict=True)
    records = []
    try:
        if next(reader, None) != list(FIELDS):
            raise HTTPException(422, "Сверьте заголовок CSV с файлом экспорта")
        for cells in reader:
            values = dict(zip(FIELDS, cells, strict=True))
            records.append(
                Observation.model_validate(
                    {
                        **values,
                        "seconds": float(values["seconds"]),
                        "ease": int(values["ease"]) if values["ease"] else None,
                    }
                )
            )
    except (csv.Error, ValueError):
        raise HTTPException(422, f"Проверьте строку {reader.line_num} в файле CSV") from None
    return _append(records)


@router.get("/usability.csv")
def export_csv() -> Response:
    with connection() as db:
        rows = _records(db)
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(r.model_dump() for r in rows)
    return Response(
        out.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="usability.csv"'},
    )
