"""Estimate mean concurrent provider calls from verified full-agent dev runs."""

import argparse
import json
import math
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from statistics import mean, median
from typing import Any

from citizen_support.integrations import budget
from evaluation import dataset
from evaluation.experiments.checkpoint import _charges
from evaluation.schema import Result

type Data = dict[str, Any]
RATES = (2, 10, 30)


class CapacityError(ValueError):
    """Only fixed messages, never echo a run, path, input or provider response."""


def _stats(times: list[int], messages: int) -> Data:
    times.sort()
    total = sum(times)
    # Little's law, using summed time spent inside the API calls per attempted message.
    load = {str(rate): total * rate for rate in RATES}
    return dict(
        calls=len(times),
        total_ms=total,
        mean_ms=mean(times) if times else None,
        median_ms=median(times) if times else None,
        p95_ms=times[math.ceil(0.95 * len(times)) - 1] if times else None,
        max_ms=times[-1] if times else None,
        calls_per_message=len(times) / messages,
        mean_slots={k: v / (1000 * messages) for k, v in load.items()},
        minimum_slots={k: math.ceil(v / (1000 * messages)) for k, v in load.items()},
        slots_at_70_percent={k: math.ceil(v / (700 * messages)) for k, v in load.items()},
    )


def _window(
    db: sqlite3.Connection, path: Path, run_id: str, n: int, calls: int, seen: set[int]
) -> list[sqlite3.Row]:
    matches = db.execute(
        """SELECT run,last,charges FROM trial_progress
           WHERE mode='agent' AND active=0 AND amount=? AND sha=? AND spec=?""",
        (n, dataset.digest(path / "agent.jsonl"), dataset.digest(path / "run.json")),
    ).fetchall()
    if len(matches) != 1 or matches[0]["run"] != run_id:
        raise CapacityError("No unique matching checkpoint")
    last = matches[0]["last"]
    if (
        calls <= 0
        or type(last) is not int
        or last < calls
        or matches[0]["charges"] != _charges(db, last)
    ):
        raise CapacityError("Missing or altered ledger history")
    first = last - calls + 1
    conflict = db.execute(
        """SELECT 1 FROM trial_progress WHERE last BETWEEN ? AND ?
           AND NOT (run=? AND mode='agent') LIMIT 1""",
        (first, last, run_id),
    ).fetchone()
    if conflict or any(first <= i <= last for i in seen):
        raise CapacityError("Duplicate or overlapping accounting windows")
    rows = db.execute(
        """SELECT id,model,prompt,completion,elapsed_ms,actual,reserved
           FROM charges WHERE id BETWEEN ? AND ? ORDER BY id""",
        (first, last),
    ).fetchall()
    if len(rows) != calls or any(row["id"] != first + i for i, row in enumerate(rows)):
        raise CapacityError("Missing provider calls")
    seen.update(range(first, last + 1))
    return rows


def _check_case(item: Result, rows: list[sqlite3.Row], times: dict[str, list[int]]) -> None:
    # Cases run sequentially. Within a case, calls can overlap and arrive in any order.
    expected = dict(
        llm_calls=0,
        embedding_calls=0,
        metered_calls=len(rows),
        input_tokens=0,
        output_tokens=0,
        embedding_tokens=0,
    )
    cost = 0
    for row in rows:
        if (
            any(
                type(row[k]) is not int or row[k] < 0
                for k in ("elapsed_ms", "actual", "reserved", "prompt", "completion")
            )
            or not row["prompt"]
        ):
            raise CapacityError("Unsettled or malformed provider charge")
        model = row["model"]
        if model == budget.GPT:
            expected["llm_calls"] += 1
            expected["input_tokens"] += row["prompt"]
            expected["output_tokens"] += row["completion"]
            amount = (
                row["prompt"] * budget.RATES["prompt"]
                + row["completion"] * budget.RATES["completion"]
            )
        elif model == budget.QWEN and row["completion"] == 0:
            expected["embedding_calls"] += 1
            expected["embedding_tokens"] += row["prompt"]
            amount = row["prompt"] * budget.RATES["embedding"]
        else:
            raise CapacityError("Unexpected provider charge")
        if amount != row["actual"] or amount > row["reserved"]:
            raise CapacityError("Charge differs from the recorded tariff")
        cost += amount
        times[model].append(row["elapsed_ms"])
    if (
        item.usage != expected
        or item.cost_rub is None
        or abs(cost - item.cost_rub * budget.NANO) > 0.5
    ):
        raise CapacityError("Per-case usage or cost does not match the ledger")


def report(ledger: Path, runs: Sequence[Path]) -> Data:
    ids = [case.id for case in dataset.dataset("dev")]
    dev = dataset.digest(dataset.ROOT / "dev.jsonl")
    if not ids or not runs or len(set(ids)) != len(ids):
        raise CapacityError("Provide complete, nonempty development runs")
    times: dict[str, list[int]] = {budget.GPT: [], budget.QWEN: []}
    seen: set[int] = set()
    baseline = None
    messages = errors = 0
    with closing(sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        for path in runs:
            spec = json.loads((path / "run.json").read_text())
            if (
                not isinstance(spec, dict)
                or spec.get("split") != "dev"
                or spec.get("demo") is not False
                or spec.get("variant") != "full"
            ):
                raise CapacityError("Only real full-agent development runs are eligible")
            identity = [
                spec[k]
                for k in ("source", "dataset", "corpus", "knowledge", "llm", "embedding", "prices")
            ]
            if (
                not all(identity)
                or spec["dataset"] != dev
                or spec["llm"] != budget.GPT
                or f":{budget.QWEN}:float:" not in spec["embedding"]
                or spec["prices"] != list(budget.TARIFFS)
                or dataset.digest(path / "manual" / "corpus.jsonl") != spec["corpus"]
                or baseline is not None
                and identity != baseline
            ):
                raise CapacityError("Incompatible source, data, corpus, model, or tariff")
            baseline = identity
            items = dataset.read_rows(path / "agent.jsonl", Result)
            if [r.id for r in items] != ids or (path / "agent.partial").exists():
                raise CapacityError("Incomplete or reordered agent results")
            if any(
                bool(r.error) == bool(r.turns) or any(x < 0 for x in r.usage.values())
                for r in items
            ):
                raise CapacityError("Uncertain message count or invalid usage")
            counts = [r.usage["llm_calls"] + r.usage["embedding_calls"] for r in items]
            charges = _window(db, path, spec["run_id"], len(ids), sum(counts), seen)
            start = 0
            for item, count in zip(items, counts, strict=True):
                _check_case(item, charges[start : start + count], times)
                start += count
                messages += max(1, len(item.turns))
                errors += bool(item.error)
    llm, embedding = times[budget.GPT], times[budget.QWEN]
    return dict(
        runs=len(runs),
        appeals=len(runs) * len(ids),
        messages=messages,
        technical_errors=errors,
        llm=_stats(llm, messages),
        embedding=_stats(embedding, messages),
        all=_stats(llm + embedding, messages),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("runs", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        summary = report(args.ledger, args.runs)
    except CapacityError as exc:
        parser.error(str(exc))
    except (OSError, sqlite3.Error, TypeError, KeyError, ValueError, OverflowError):
        parser.error("Incomplete or unreadable development run or ledger")
    print(json.dumps(summary, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
