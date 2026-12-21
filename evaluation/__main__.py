"""Run from the repository root with PYTHONPATH=backend/src python -m evaluation."""

import argparse
import asyncio
import json
import shutil
import sqlite3
from pathlib import Path

from citizen_support.core.config import settings
from citizen_support.database.db import engine
from citizen_support.integrations import budget, cloud
from evaluation.dataset import Audit, dataset, inspect_splits, validate_audit
from evaluation.experiments.protocol import (
    automatic,
    directory,
    import_human,
    manifest,
    prepare,
    save,
)
from evaluation.experiments.review import blind, report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Сравнение ручной обработки, чата и агента ФНС")
    sub = parser.add_subparsers(dest="action", required=True)
    check = sub.add_parser(
        "check", help="Проверить выборки и при необходимости экспертные заключения"
    )
    check.add_argument("--audit", type=Path)
    check.add_argument("--split", choices=["dev", "control"], default="control")
    check.add_argument("--schema", action="store_true")
    for name in ("prepare", "manual-next", "manual-import", "auto", "blind", "report"):
        command = sub.add_parser(name)
        command.add_argument("run", help="Уникальное имя прогона")
        if name == "prepare":
            command.add_argument(
                "--variant", choices=["full", "lexical", "no_guides"], default="full"
            )
            command.add_argument("--split", choices=["dev", "control"], default="dev")
            command.add_argument(
                "--audit", type=Path, help="Утверждённый аудит JSONL, обязателен для control"
            )
            command.add_argument(
                "--rates",
                type=float,
                nargs=3,
                metavar=("INPUT", "OUTPUT", "EMBEDDING"),
                help="Тарифы в рублях за миллион токенов на дату прогона",
            )
        elif name == "auto":
            command.add_argument("mode", choices=["agent", "chat"])
            command.add_argument("--confirm-control", action="store_true")
            command.add_argument(
                "--resume",
                action="store_true",
                help="Подтвердить продолжение dev без повторной обработки завершённых обращений",
            )
            command.add_argument(
                "--limit-rub", type=float, help="Лимит расходов на запуск, обязателен для control"
            )
        elif name == "blind":
            command.add_argument(
                "--modes",
                nargs="+",
                choices=["manual", "chat", "agent"],
                default=["manual", "chat", "agent"],
            )
        else:
            command.add_argument("input", type=Path)
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    action = args.action
    if action == "check":
        if args.schema and not args.audit:
            print(json.dumps(Audit.model_json_schema(), indent=2))
            return
        inspect_splits(dataset("dev"), dataset("control"))
        if args.audit:
            validate_audit(args.split, args.audit)
        print(json.dumps(Audit.model_json_schema(), indent=2) if args.schema else "OK")
        return
    path = directory(args.run)
    try:
        if action == "prepare":
            if args.split == "control" and args.audit is None:
                raise ValueError("Provide approved --audit before preparing control")
            if args.audit:
                validate_audit(args.split, args.audit)
            rates = args.rates or (budget.TARIFFS if settings.cloud_ledger_file else None)
            await prepare(path, args.split, rates, variant=args.variant)
            if args.audit:
                shutil.copyfile(args.audit, path / "audit.jsonl")
        elif action == "auto":
            if not settings.cloud_ledger_file:
                raise ValueError("Set CLOUD_LEDGER_FILE for paid experiments")
            if manifest(path)["split"] == "control" and (
                not args.confirm_control or args.limit_rub is None
            ):
                raise ValueError("Control requires --confirm-control and --limit-rub")
            if args.resume and (args.limit_rub is None or args.confirm_control):
                raise ValueError("Use --resume only with dev and a new --limit-rub")
            await automatic(path, args.mode, limit_rub=args.limit_rub, resume=args.resume)
        elif action == "blind":
            blind(path, list(dict.fromkeys(args.modes)))
        elif action == "report":
            save(path / "report.json", report(path, args.input))
        else:
            for reply in import_human(path, args.input, preview=action == "manual-next"):
                print(json.dumps(reply, ensure_ascii=False))
    finally:
        await cloud.close()
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (OSError, ValueError, sqlite3.Error, budget.BudgetError) as error:
        raise SystemExit(str(error)) from None
