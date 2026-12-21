"""Write-ahead attempt markers in the same SQLite ledger as the spending reservations."""

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from citizen_support.integrations import budget
from evaluation.dataset import digest, read_rows
from evaluation.experiments.automatic import System
from evaluation.schema import Case, Result


def _charges(db: sqlite3.Connection, last: int) -> str:
    # Later reservations from unrelated runs may be appended, never discount old charges.
    h = hashlib.sha256()
    for row in db.execute(
        "SELECT id,model,started,reserved,actual FROM charges WHERE id<=? ORDER BY id", (last,)
    ):
        h.update(json.dumps(tuple(row)).encode())
    return h.hexdigest()


class Checkpoint:
    def __init__(self, path: Path, mode: System, ledger: Path, run: str):
        self.ledger = ledger
        self.key = (run, mode)
        self.spec = digest(path / "run.json")
        self.partial = path / f"{mode}.partial"
        self.content = hashlib.sha256()

    def initialize(self) -> None:
        with closing(sqlite3.connect(self.ledger)) as db, db:
            budget.ensure_schema(db)
            db.execute("""CREATE TABLE IF NOT EXISTS trial_progress(
                run TEXT, mode TEXT, spec TEXT, amount INTEGER DEFAULT 0,
                active INTEGER DEFAULT 0, sha TEXT, last INTEGER, charges TEXT,
                PRIMARY KEY(run,mode))""")
            db.execute(
                "INSERT INTO trial_progress(run,mode,spec) VALUES (?,?,?)",
                (*self.key, self.spec),
            )

    def verify(self, cases: list[Case]) -> int:
        if not self.ledger.is_file() or not self.partial.is_file():
            raise ValueError("Missing checkpoint")
        with closing(sqlite3.connect(self.ledger)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT * FROM trial_progress WHERE run=? AND mode=?", self.key
            ).fetchone()
            raw = self.partial.read_bytes()
            self.content = hashlib.sha256(raw)
            if (
                not row
                or row["active"]
                or not 0 < row["amount"] <= len(cases)
                or row["spec"] != self.spec
                or row["sha"] != self.content.hexdigest()
                or row["charges"] != _charges(db, row["last"])
            ):
                raise ValueError("Missing or inconsistent checkpoint")
        saved = read_rows(self.partial, Result)
        expected = [c.id for c in cases[: row["amount"]]]
        if [r.id for r in saved] != expected or not raw.endswith(b"\n"):
            raise ValueError("Unexpected partial result order")
        return len(saved)

    def start(self, index: int) -> None:
        # A hard stop after this commit is ambiguous: do not risk sending the case twice.
        with closing(sqlite3.connect(self.ledger)) as db, db:
            changed = db.execute(
                "UPDATE trial_progress SET active=1 "
                "WHERE run=? AND mode=? AND spec=? AND amount=? AND active=0",
                (*self.key, self.spec, index),
            )
            if changed.rowcount != 1:
                raise ValueError("Attempt is not safe to start")

    def complete(self, index: int, data: bytes) -> None:
        self.content.update(data)
        if self.content.hexdigest() != digest(self.partial):
            raise ValueError("Partial results changed during processing")
        with closing(sqlite3.connect(self.ledger)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT last,charges FROM trial_progress WHERE run=? AND mode=?", self.key
            ).fetchone()
            if not previous or (index and _charges(db, previous[0]) != previous[1]):
                raise ValueError("Earlier charges changed during processing")
            last = db.execute("SELECT coalesce(max(id),0) FROM charges").fetchone()[0]
            changed = db.execute(
                "UPDATE trial_progress SET active=0,amount=amount+1,sha=?,last=?,charges=? "
                "WHERE run=? AND mode=? AND spec=? AND amount=? AND active=1",
                (self.content.hexdigest(), last, _charges(db, last), *self.key, self.spec, index),
            )
            if changed.rowcount != 1:
                raise ValueError("Attempt could not be committed")
