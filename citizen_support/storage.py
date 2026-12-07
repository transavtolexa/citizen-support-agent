"""Local persistence for the operator's appeal queue."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REVIEW_DECISIONS = {
    "pending": "Ожидает проверки",
    "accepted": "Черновик принят",
    "specialist": "Требуется специалист",
}
PERSISTED_FIELDS = (
    "request_id", "masked_text", "category", "category_name", "priority", "recipient_role",
    "route_codes", "needs_human", "status", "reason", "draft", "sources",
    "retrieved", "mode", "model", "elapsed_ms",
)


class ReviewConflict(RuntimeError):
    """The card was updated after the operator opened it."""


@dataclass(frozen=True)
class AppealCard:
    id: int
    created_at: str
    result: dict[str, Any]
    decision: str
    operator_draft: str | None
    reviewed_at: str | None
    revision: int

    @property
    def draft(self) -> str:
        if self.operator_draft is not None:
            return self.operator_draft
        return self.result.get("draft", "")


class AppealQueue:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS appeals (
                    id INTEGER PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    result TEXT NOT NULL,
                    decision TEXT NOT NULL DEFAULT 'pending',
                    operator_draft TEXT,
                    reviewed_at TEXT,
                    revision INTEGER NOT NULL DEFAULT 0
                )
            """)

    def add(self, result: dict[str, Any]) -> int:
        payload = {field: result[field] for field in PERSISTED_FIELDS if field in result}
        serialized = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                "INSERT INTO appeals (created_at, result) VALUES (?, ?)",
                (datetime.now(timezone.utc).isoformat(timespec="seconds"), serialized),
            )
            if cursor.lastrowid is None:
                raise RuntimeError("The queue did not return a card ID.")
            return cursor.lastrowid

    def cards(self) -> list[AppealCard]:
        with closing(self._connect()) as connection:
            rows = connection.execute("SELECT * FROM appeals ORDER BY id DESC").fetchall()
        return [
            AppealCard(
                id=row["id"],
                created_at=row["created_at"],
                result=json.loads(row["result"]),
                decision=row["decision"],
                operator_draft=row["operator_draft"],
                reviewed_at=row["reviewed_at"],
                revision=row["revision"],
            )
            for row in rows
        ]

    def review(self, card: AppealCard, decision: str, draft: str) -> None:
        if decision not in REVIEW_DECISIONS:
            raise ValueError("Неизвестный статус проверки.")
        if decision == "accepted" and not draft.strip():
            raise ValueError("Добавьте черновик ответа, прежде чем принять его.")
        reviewed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                """
                UPDATE appeals
                SET decision = ?, operator_draft = ?, reviewed_at = ?, revision = revision + 1
                WHERE id = ? AND revision = ?
                """,
                (decision, draft, reviewed_at, card.id, card.revision),
            )
            if cursor.rowcount == 0:
                raise ReviewConflict("Карточка уже обновлена. Проверьте текущую версию.")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection
