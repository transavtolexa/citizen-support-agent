"""Opt-in, durable Cloud.ru spending cap for development runs. No payloads or credentials."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Final

# Integer nanoroubles per token, including VAT, catalogue checked 2026-12-20.
RATES: Final = {"prompt": 15860, "completion": 61000, "embedding": 854}
LIMIT: Final = 80_000_000_000
MAX_OUTPUT: Final = 2048
GPT: Final = "openai/gpt-oss-120b"
QWEN: Final = "Qwen/Qwen3-Embedding-0.6B"


class BudgetError(RuntimeError):
    """Refuse the request before network I/O if the reservation is unsafe."""


def reserve(path: Path, model: str, inputs: int = 1) -> int:
    if model == GPT and inputs == 1:
        ceiling = 135168 * RATES["prompt"] + MAX_OUTPUT * RATES["completion"]
    elif model == QWEN and 1 <= inputs <= 32:
        ceiling = inputs * 32768 * RATES["embedding"]
    else:
        raise BudgetError("Нет надёжной оценки стоимости запроса")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS charges (
            id INTEGER PRIMARY KEY, model TEXT NOT NULL, started TEXT DEFAULT CURRENT_TIMESTAMP,
            reserved INTEGER NOT NULL, actual INTEGER, prompt INTEGER, completion INTEGER,
            elapsed_ms INTEGER)""")
        db.execute("BEGIN IMMEDIATE")
        held = db.execute(
            "SELECT coalesce(sum(coalesce(actual,reserved)),0) FROM charges"
        ).fetchone()
        if held[0] + ceiling > LIMIT:
            raise BudgetError("Недостаточно бюджета для следующего запроса")
        row = db.execute("INSERT INTO charges(model,reserved) VALUES(?,?)", (model, ceiling))
        assert row.lastrowid is not None
        return row.lastrowid


def settle(path: Path, ticket: int, prompt: int, completion: int, elapsed_ms: int) -> None:
    """An unconfirmed request retains its full reservation, including after process death."""
    if prompt <= 0 or completion < 0:
        return
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        model, bound = db.execute(
            "SELECT model,reserved FROM charges WHERE id=? AND actual IS NULL", (ticket,)
        ).fetchone()
        cost = prompt * RATES["embedding" if model == QWEN else "prompt"]
        cost += completion * RATES["completion"]
        if cost > bound:
            raise BudgetError("Превышена расчётная граница стоимости")
        db.execute(
            "UPDATE charges SET actual=?,prompt=?,completion=?,elapsed_ms=? WHERE id=?",
            (cost, prompt, completion, elapsed_ms, ticket),
        )
