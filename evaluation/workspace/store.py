"""Single-host research state. Accounts and sessions never enter experiment exports."""

import fcntl
import hashlib
import json
import os
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, BinaryIO, Literal

from fastapi import Depends, HTTPException, Request, Response

from citizen_support.core.config import settings
from evaluation.dataset import digest, validate_audit
from evaluation.experiments import protocol

type Role = Literal["manual", "audit", "review"]
type Data = dict[str, Any]
ROOT = Path(os.getenv("RESEARCH_DIR", "var/research"))
PREFIX = "/api/research"
COOKIE = "research_session"
EXPORTS = {
    "run.json",
    "audit.jsonl",
    "submissions.jsonl",
    "manual.jsonl",
    "timing.jsonl",
    "chat.jsonl",
    "agent.jsonl",
    "ratings.jsonl",
    "checks.jsonl",
    "report.json",
    "report.csv",
    "report.svg",
}
_SEALED = EXPORTS | {
    "manual/corpus.jsonl",
    "manual/questions.jsonl",
    "key.json",
    "review/items.jsonl",
    "review/schema.json",
    "review/corpus.jsonl",
}


@dataclass(frozen=True)
class Identity:
    name: str
    run: str
    role: str


def token_hash(token: str) -> str:
    # Tokens are server-generated secrets with 256 random bits, never human passwords.
    return hashlib.sha256(token.encode()).hexdigest()


def launch_lock() -> BinaryIO:
    """Keep the set of results open until the paid worker publishes its file."""
    handle = (ROOT / "launch.lock").open("a+b")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise HTTPException(409, "Дождитесь окончания запуска или формирования пакета") from None
    except OSError:
        handle.close()
        raise
    return handle


@contextmanager
def connection(*, write: bool = False) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(ROOT / "state.sqlite", timeout=10)) as db:
        db.row_factory = sqlite3.Row
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db


def initialize() -> None:
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    (ROOT / "runs").mkdir(mode=0o700, exist_ok=True)
    password = ROOT / "coordinator_password"
    if not password.exists():
        with password.open("x") as handle:
            password.chmod(0o600)
            handle.write(secrets.token_urlsafe(32) + "\n")
    if len(password.read_text().strip()) < 32:
        raise RuntimeError("Некорректный ключ координатора")
    with connection() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS runs(name TEXT PRIMARY KEY, total INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS files(run TEXT, file TEXT, sha TEXT, PRIMARY KEY(run,file));
        CREATE TABLE IF NOT EXISTS accounts(
            run TEXT, name TEXT, role TEXT, secret TEXT UNIQUE, revoked INTEGER DEFAULT 0,
            PRIMARY KEY(run,name)
        );
        CREATE TABLE IF NOT EXISTS sessions(
            sid TEXT PRIMARY KEY, run TEXT, name TEXT, role TEXT, expires REAL
        );
        CREATE TABLE IF NOT EXISTS assignments(
            run TEXT, role TEXT, item TEXT, owner TEXT, ticket TEXT UNIQUE,
            opened REAL, last REAL, active REAL DEFAULT 0, paused INTEGER DEFAULT 0,
            turns TEXT DEFAULT '[]', draft TEXT, result TEXT, previous TEXT, first_owner TEXT,
            PRIMARY KEY(run,role,item)
        );
        CREATE INDEX IF NOT EXISTS inbox ON assignments(run,role,owner);
        CREATE TABLE IF NOT EXISTS timing(
            run TEXT, item TEXT, owner TEXT, turn INTEGER, event TEXT, at REAL, active REAL
        );
        CREATE TABLE IF NOT EXISTS usability(
            session TEXT, role TEXT, device TEXT, task TEXT, outcome TEXT, seconds REAL, ease INTEGER,
            PRIMARY KEY(session,task)
        );
        """)
        (ROOT / "state.sqlite").chmod(0o600)


def login(response: Response, password: str) -> Identity:
    now = time.time()
    secret = token_hash(password)
    with connection(write=True) as db:
        if secrets.compare_digest(
            secret, token_hash((ROOT / "coordinator_password").read_text().strip())
        ):
            identity = Identity("Координатор", "", "coordinator")
        else:
            row = db.execute(
                "SELECT name,run,role FROM accounts WHERE secret=? AND revoked=0", (secret,)
            ).fetchone()
            if not row:
                raise HTTPException(401, "Неверный код доступа")
            identity = Identity(*row)
        session = secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
        if identity.run:
            db.execute("DELETE FROM sessions WHERE run=? AND name=?", (identity.run, identity.name))
        db.execute(
            "INSERT INTO sessions VALUES (?,?,?,?,?)",
            (token_hash(session), identity.run, identity.name, identity.role, now + 43200),
        )
    response.set_cookie(
        COOKIE,
        session,
        httponly=True,
        secure=settings.secure_cookie,
        samesite="strict",
        path=PREFIX,
        max_age=43200,
    )
    return identity


def logout(request: Request, response: Response) -> None:
    with connection(write=True) as db:
        db.execute(
            "DELETE FROM sessions WHERE sid=?", (token_hash(request.cookies.get(COOKIE, "")),)
        )
    response.delete_cookie(COOKIE, path=PREFIX)


def signed_in(request: Request) -> Identity | None:
    cookie = request.cookies.get(COOKIE)
    if not cookie:
        return None
    with connection() as db:
        row = db.execute(
            "SELECT name,run,role FROM sessions WHERE sid=? AND expires>?",
            (token_hash(cookie), time.time()),
        ).fetchone()
    return Identity(*row) if row else None


def coordinator(request: Request) -> None:
    if (user := signed_in(request)) is None or user.role != "coordinator":
        raise HTTPException(403, "Нужен доступ координатора")


def participant(request: Request) -> Identity:
    if not (user := signed_in(request)) or not user.run:
        raise HTTPException(403, "Нужен код участника")
    return user


Participant = Annotated[Identity, Depends(participant)]


def name_path(run: str) -> Path:
    return ROOT / "runs" / protocol.directory(run).name


def verify(db: sqlite3.Connection, path: Path) -> Data:
    if not db.execute("SELECT 1 FROM runs WHERE name=?", (path.name,)).fetchone():
        raise HTTPException(404, "Эксперимент не найден")
    signed = dict(db.execute("SELECT file,sha FROM files WHERE run=?", (path.name,)))
    # Refuse an orphaned publication after an interrupted commit, including an audit
    # that would otherwise open the holdout merely by being copied into the folder.
    for file in _SEALED - signed.keys():
        if (path / file).exists():
            raise HTTPException(409, "Найдены незарегистрированные файлы эксперимента")
    for file, sha in signed.items():
        if not (path / file).is_file() or digest(path / file) != sha:
            raise HTTPException(409, "Нарушена целостность файлов эксперимента")
    return protocol.manifest(path)


def register(db: sqlite3.Connection, path: Path, *files: str) -> None:
    for file in files:
        db.execute("INSERT INTO files VALUES(?,?,?)", (path.name, file, digest(path / file)))


def require_audit(path: Path, spec: Data) -> None:
    if spec["split"] == "control":
        if not (path / "audit.jsonl").exists():
            raise HTTPException(409, "Сначала завершите аудит контрольной разметки")
        validate_audit("control", path / "audit.jsonl")


def results_visible(path: Path, spec: Data) -> bool:
    return spec["split"] == "dev" or (path / "report.json").is_file()


def downloads(path: Path, spec: Data) -> list[str]:
    files = EXPORTS if results_visible(path, spec) else EXPORTS - {"agent.jsonl", "chat.jsonl"}
    return sorted(file for file in files if (path / file).is_file())


def coordinator_path(run: str, request: Request) -> Path:
    """Shared guard for every paid endpoint, including status and downloads."""
    coordinator(request)
    path = name_path(run)
    with connection() as db:
        require_audit(path, verify(db, path))
    return path


def jsonl(path: Path) -> list[Data]:
    return [json.loads(line) for line in path.read_text().splitlines()]
