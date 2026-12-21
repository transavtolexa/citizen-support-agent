"""Structural checks only. These estimates never infer semantic matches or human ratings."""

import argparse
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from statistics import mean, median
from typing import Any

from citizen_support.core.schemas import PRIORITIES
from evaluation.dataset import dataset
from evaluation.experiments.protocol import manifest
from evaluation.experiments.review import read_results
from evaluation.metrics.scoring import classification, interval, ranking
from evaluation.schema import Case, Mode, Result


def preview(cases: Sequence[Case], results: dict[str, Result], mode: Mode) -> dict[str, Any]:
    """Compare sets/multisets without relying on model ordering. Include failed cases."""
    if not cases or mode == "manual":
        raise ValueError("Provide automated results and a nonempty dataset")
    totals: Counter[str] = Counter()
    expected: Counter[str] = Counter()
    predicted: Counter[str] = Counter()
    hits: Counter[str] = Counter()
    times, costs, ranks = [], [], []
    for case in cases:
        row = results.get(case.id, Result(id=case.id, turns=[], error="missing"))
        first = row.turns[0].tasks if row.turns else []
        last = row.turns[-1].tasks if row.turns else []
        goals = case.tasks
        truth = {g.first for g in goals}
        got = {p.category for p in first}
        expected.update(truth)
        predicted.update(got)
        hits.update(truth & got)
        totals["accuracy"] += truth == got
        totals["task_count_accuracy"] += len(first) == len(goals)
        totals["topic_accuracy"] += Counter(t.subcategory for t in last) == Counter(
            t.subcategory for t in goals
        )
        totals["decision_accuracy"] += Counter(t.decision for t in last) == Counter(
            t.decision for t in goals
        )
        totals["priority_accuracy"] += max(
            (p.priority for p in last), key=PRIORITIES.index, default=None
        ) == max((g.priority for g in goals), key=PRIORITIES.index)
        totals["recipient_accuracy"] += Counter(t.recipient for t in last) == Counter(
            t.recipient for t in goals
        )
        transfers: dict[int, int] = {}
        ids = set()
        for step, turn in enumerate(row.turns, 1):
            for task in turn.tasks:
                ids.add(task.task_id)
                if task.decision == "ESCALATE":
                    transfers.setdefault(task.task_id, step)
        due = Counter(1 + len(g.clarify) for g in goals if g.decision == "ESCALATE")
        totals["required"] += bool(due)
        totals["timely"] += bool(due) and due <= Counter(transfers.values())
        totals["handoffs"] += bool(transfers)
        totals["extra_handoffs"] += bool(transfers) and not due
        totals["automation"] += (
            not row.error
            and not transfers
            and len(goals) == len(last) == len(ids)
            and all(p.decision in {"ANSWER", "OUT_OF_SCOPE"} for p in last)
        )
        totals["errors"] += bool(row.error)
        if row.turns and not row.error:
            times.append(sum(t.seconds for t in row.turns))
        if row.cost_rub is not None:
            costs.append(row.cost_rub)
        # One unambiguous target only. Multi-task alignment requires independent review.
        if mode == "agent" and len(goals) == 1 and goals[0].decision == "ANSWER":
            ranks.append(
                ranking(set(goals[0].evidence), last[0].retrieved if len(last) == 1 else [], 5)
            )
    n = len(cases)
    indicators = (
        "accuracy",
        "task_count_accuracy",
        "topic_accuracy",
        "priority_accuracy",
        "recipient_accuracy",
        "decision_accuracy",
        "automation",
    )
    return {
        "n": n,
        **classification(expected, predicted, hits),
        **{name: totals[name] / n for name in indicators},
        "intervals_95": {name: interval(totals[name], n) for name in indicators},
        "mandatory_recall": totals["timely"] / totals["required"] if totals["required"] else None,
        "mandatory_total": totals["required"],
        "unnecessary_escalations": totals["extra_handoffs"] / totals["handoffs"]
        if totals["handoffs"]
        else None,
        "extra_handoffs": totals["extra_handoffs"],
        "handoffs": totals["handoffs"],
        "errors": totals["errors"],
        "timed": len(times),
        "mean_seconds": mean(times) if times else None,
        "median_seconds": median(times) if times else None,
        "cost_rub": sum(costs) if len(costs) == n else None,
        "rub_per_appeal": mean(costs) if len(costs) == n else None,
        "single_retrieval_n": len(ranks) if mode == "agent" else None,
        "single_recall_at_5": mean(r[0] for r in ranks) if ranks else None,
        "single_mrr": mean(r[1] for r in ranks) if ranks else None,
        "correct_automation": None,
        "answer_accuracy": None,
    }


def from_run(path: Path, mode: Mode) -> dict[str, Any]:
    split = manifest(path)["split"]
    if split == "control" and not (path / "report.json").is_file():
        raise ValueError("Control remains blinded until report")
    cases = dataset(split)
    return preview(cases, read_results(path, mode, {c.id for c in cases}), mode)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    if manifest(args.path)["split"] != "dev":
        parser.error("Preliminary comparison is only for development data")
    print(json.dumps({m: from_run(args.path, m) for m in ("chat", "agent")}, indent=2))
