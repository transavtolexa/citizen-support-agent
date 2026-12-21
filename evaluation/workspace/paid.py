"""One explicitly authorized experiment at a time on the private research volume."""

import asyncio
import csv
import io
import sqlite3
from pathlib import Path
from typing import Annotated, BinaryIO

import structlog
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field, StrictBool

from citizen_support.core.config import settings
from citizen_support.integrations import budget
from evaluation.experiments import protocol
from evaluation.experiments.automatic import System
from evaluation.metrics.preliminary import from_run

from . import store
from .runs import Input
from .store import Data

router = APIRouter(prefix="/runs/{run}")
type RunPath = Annotated[Path, Depends(store.coordinator_path)]
MODES: tuple[System, ...] = ("chat", "agent")
_jobs: dict[tuple[Path, System], asyncio.Task[None]] = {}
log = structlog.get_logger(__name__)


class Launch(Input):
    mode: System
    confirmed: StrictBool
    limit_rub: float = Field(ge=3, le=budget.LIMIT / budget.NANO, allow_inf_nan=False)
    resume: StrictBool = False
    processed: int | None = Field(default=None, ge=1)


def _mode(path: Path, mode: System, total: int, *, show_metrics: bool) -> Data:
    final = path / f"{mode}.jsonl"
    partial = path / f"{mode}.partial"
    metrics = None
    count = 0
    resumable = False
    if final.is_file():
        state = "done"
        count = total
        if show_metrics:
            metrics = {
                k: v
                for k, v in from_run(path, mode).items()
                if isinstance(v, (float, int)) or v is None
            }
    else:
        state = (
            "running" if (path, mode) in _jobs else "incomplete" if partial.exists() else "ready"
        )
        if partial.exists():
            try:
                with partial.open("rb") as f:
                    count = sum(line.endswith(b"\n") for line in f)
            except FileNotFoundError:
                # The worker just atomically published the result. Refresh on the next poll.
                state = "running"
            if state == "incomplete":
                try:
                    resumable = protocol.resume_point(path, mode) == count
                except (OSError, ValueError, sqlite3.Error):
                    pass
    return dict(
        status=state,
        processed=count,
        total=total,
        resumable=resumable,
        estimate_rub=protocol.estimate(mode, total - count if resumable else total),
        metrics=metrics,
    )


def _unavailable(path: Path, spec: Data, remaining: float) -> str | None:
    if spec["demo"] or settings.demo:
        return "Демонстрационный режим. Для запуска нужны оба ключа Cloud.ru и новый эксперимент."
    if settings.cloud_ledger_file is None:
        return "Не настроен журнал расходов."
    if remaining < 3:
        return "Недостаточно средств для резервирования запроса."
    if spec["split"] == "control" and not (path / "manual.jsonl").is_file():
        return "Сначала завершите ручную обработку всех контрольных обращений."
    if (path / "key.json").exists():
        return "Ответы уже переданы на слепую проверку."
    try:
        protocol.check_configuration(path, spec)
    except (ValueError, OSError):
        return "Проверьте версию системы, тарифы, полноту ручной обработки и аудит."
    return None


@router.get("/auto")
def status(path: RunPath) -> Data:
    with store.connection() as db:
        spec = store.verify(db, path)
        total = db.execute("SELECT total FROM runs WHERE name=?", (path.name,)).fetchone()[0]
        show_metrics = store.results_visible(path, spec)
        modes = {m: _mode(path, m, total, show_metrics=show_metrics) for m in MODES}
    ledger = settings.cloud_ledger_file
    held = budget.held(ledger) if ledger else 0
    remaining = max(0, budget.LIMIT - held) // (budget.NANO // 100) / 100
    reason = _unavailable(path, spec, remaining)
    return dict(
        enabled=not reason,
        reason=reason,
        remaining_rub=remaining,
        price_date=budget.PRICE_DATE,
        rates=budget.TARIFFS,
        modes=modes,
    )


def _publish(pending: Path, target: Path) -> None:
    with store.connection(write=True) as db:
        store.verify(db, target.parent)
        if target.exists() or (target.parent / "key.json").exists():
            raise ValueError("This run is already frozen")
        pending.rename(target)
        store.register(db, target.parent, target.name)


async def _run(path: Path, body: Launch, lock: BinaryIO) -> None:
    try:
        await protocol.automatic(
            path,
            body.mode,
            limit_rub=body.limit_rub,
            resume=body.resume,
            processed=body.processed,
            publish=_publish,
        )
        log.info("experiment_finished", mode=body.mode)
    except Exception as exc:
        # Never include provider responses, credentials or evaluation contents in logs.
        log.warning("experiment_interrupted", mode=body.mode, error=type(exc).__name__)
    finally:
        _jobs.pop((path, body.mode), None)
        lock.close()


async def shutdown() -> None:
    active = list(_jobs.values())
    for task in active:
        task.cancel()
    await asyncio.gather(*active, return_exceptions=True)


@router.post("/auto", status_code=202)
async def launch(path: RunPath, body: Launch) -> Data:
    if not body.confirmed:
        raise HTTPException(422, "Укажите лимит и подтвердите расход")
    lock = store.launch_lock()
    try:
        state = await asyncio.to_thread(status, path)
        mode = state["modes"][body.mode]
        ledger = settings.cloud_ledger_file
        if not state["enabled"] or ledger is None:
            raise HTTPException(409, state["reason"])
        if body.resume and (not mode["resumable"] or mode["processed"] != body.processed):
            raise HTTPException(409, "Продолжение недоступно. Проверьте состояние запуска.")
        if (
            not body.resume and (mode["status"] != "ready" or body.processed is not None)
        ) or body.limit_rub > state["remaining_rub"]:
            raise HTTPException(409, "Нельзя повторить запуск или превысить остаток")
        try:
            protocol.check_control_budget(path, body.mode, body.limit_rub)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        mode["status"] = "running"
        _jobs[path, body.mode] = asyncio.create_task(_run(path, body, lock))
        return state
    except BaseException:
        lock.close()
        raise


@router.get("/auto.csv")
def export(path: RunPath) -> Response:
    modes = status(path)["modes"]
    if not store.results_visible(path, protocol.manifest(path)):
        raise HTTPException(409, "Итоги контроля станут доступны после слепой проверки.")
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["mode", "preliminary_metric", "value"])
    for mode, item in modes.items():
        for name, value in (item["metrics"] or {}).items():
            writer.writerow([mode, name, value])
    return Response(
        stream.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="automatic.csv"'},
    )
