"""Import real first-line work and validate the exchange against the same citizen script."""

from pathlib import Path

from pydantic import Field

from citizen_support.core.privacy import mask
from evaluation.dataset import read_rows
from evaluation.experiments.dialogue import clean, next_reply
from evaluation.schema import Answer, Case, Record, Result, Turn


class HumanTurn(Record):
    user: str
    seconds: float = Field(ge=0, allow_inf_nan=False)
    operator_seconds: float = Field(ge=0, allow_inf_nan=False)
    tasks: list[Answer] = Field(min_length=1)


class Submission(Record):
    id: str
    turns: list[HumanTurn] = Field(max_length=3)
    error: str | None = None


def collect(cases: list[Case], path: Path) -> tuple[list[Result], list[dict[str, str]]]:
    index = {c.id: c for c in cases}
    results: dict[str, Result] = {}
    questions = []
    for item in read_rows(path, Submission):
        if item.id not in index or item.id in results:
            raise ValueError("Unknown or duplicate manual case")
        case = index[item.id]
        turns: list[Turn] = []
        for entry in item.turns:
            if next_reply(case, turns) != mask(entry.user):
                raise ValueError(f"{item.id}: wrong user message or extra turn")
            turns.append(
                Turn(
                    user=mask(entry.user),
                    tasks=[clean(t) for t in entry.tasks],
                    seconds=entry.seconds,
                    operator_seconds=entry.operator_seconds,
                )
            )
        reply = next_reply(case, turns)
        if not item.error and reply:
            questions.append({"id": item.id, "user": reply})
        results[item.id] = Result(
            id=item.id, turns=turns, error=mask(item.error) if item.error else None
        )
    if not results:
        raise ValueError("No manual submissions")
    return [results.get(c.id, Result(id=c.id, turns=[], error="missing")) for c in cases], questions
