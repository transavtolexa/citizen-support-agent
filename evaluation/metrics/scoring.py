"""Appeal-level estimators with visible denominators and blinded intent alignment."""

from collections import Counter
from collections.abc import Sequence
from math import sqrt
from statistics import mean
from typing import Any

from citizen_support.core.schemas import PRIORITIES
from evaluation.schema import Case, Mode, Result, Review


def fraction(n: float, d: int) -> dict[str, float | None]:
    return {"numerator": n, "denominator": d, "value": n / d if d else None}


def interval(hits: int, n: int) -> tuple[float, float] | None:
    """Approximate two-sided Wilson interval for appeal-level binary events."""
    if not 0 <= hits <= n:
        raise ValueError("Invalid binary counts")
    if n < 20:
        return None
    z = 1.959963984540054
    center = hits + z**2 / 2
    radius = z * sqrt(hits * (1 - hits / n) + z**2 / 4)
    return max(0.0, (center - radius) / (n + z**2)), min(1.0, (center + radius) / (n + z**2))


def classification(
    expected: Counter[str], predicted: Counter[str], tp: Counter[str]
) -> dict[str, Any]:
    categories = {}
    for category in sorted(expected.keys() | predicted.keys()):
        hits = tp[category]
        categories[category] = {
            "precision": fraction(hits, predicted[category]),
            "recall": fraction(hits, expected[category]),
            "f1": fraction(2 * hits, predicted[category] + expected[category]),
        }
    return {
        "classification": categories,
        "macro_f1": mean(float(categories[c]["f1"]["value"] or 0) for c in expected),
        "micro_precision": fraction(tp.total(), predicted.total()),
        "micro_recall": fraction(tp.total(), expected.total()),
    }


def ranking(relevant: set[str], retrieved: Sequence[str], k: int) -> tuple[float, float, float]:
    """Document Recall@K, reciprocal rank and precision, with duplicate hits removed."""
    unique = list(dict.fromkeys(retrieved))
    ranks = [i for i, doc in enumerate(unique, 1) if doc in relevant]
    hits = sum(i <= k for i in ranks)
    return hits / len(relevant), (1 / ranks[0] if ranks else 0), hits / k


def score(
    cases: Sequence[Case],
    results: dict[str, Result],
    reviews: dict[str, Review],
    mode: Mode,
    k: int = 5,
) -> dict[str, Any]:
    if not cases or k <= 0:
        raise ValueError("Provide appeals and a positive retrieval cutoff")
    counts: Counter[str] = Counter()
    tp: Counter[str] = Counter()
    predicted: Counter[str] = Counter()
    expected: Counter[str] = Counter()
    errors = []
    useful_times, durations, labor, costs = [], [], [], []
    retrieval = []
    for case in cases:
        row = results.get(case.id, Result(id=case.id, turns=[], error="missing"))
        review = reviews.get(case.id)
        if row.turns and review is None:
            raise ValueError(f"{case.id}: missing blind review")
        goals = case.tasks
        first = {t.task_id: t for t in row.turns[0].tasks} if row.turns else {}
        final = {t.task_id: t for t in row.turns[-1].tasks} if row.turns else {}
        paired = {m.goal: m for m in review.matches} if review else {}
        timeline: dict[int, int] = {}
        ids = set()
        for step, turn in enumerate(row.turns, 1):
            for task in turn.tasks:
                ids.add(task.task_id)
                if task.decision == "ESCALATE":
                    timeline.setdefault(task.task_id, step)
        if any(m.goal > len(goals) or m.task_id not in ids for m in paired.values()):
            raise ValueError(f"{case.id}: alignment outside task range")
        actual = {t.category for t in first.values()}
        truth = {g.first for g in goals}
        expected.update(truth)
        predicted.update(actual)
        tp.update(truth & actual)
        counts["accuracy"] += actual == truth
        counts["tasks"] += len(goals)
        if len(goals) > 1:
            counts["compound_tasks"] += len(goals)
            counts["compound_matched"] += len(paired)
        counts["matched"] += len(paired)
        counts["extracted"] += len(ids)
        counts["errors"] += bool(row.error)
        if row.turns and not row.error:
            durations.append(sum(t.seconds for t in row.turns))
        ok = not row.error and bool(final)
        complete = ok and len(paired) == len(goals) == len(ids) and set(final) == ids
        counts["exact_tasks"] += complete
        auto = (
            complete
            and mode != "manual"
            and not timeline
            and all(t.decision in {"ANSWER", "OUT_OF_SCOPE"} for t in final.values())
        )
        expected_priority = max((g.priority for g in goals), key=PRIORITIES.index)
        predicted_priority = max(
            (t.priority for t in final.values()), key=PRIORITIES.index, default=None
        )
        counts["priority"] += expected_priority == predicted_priority
        if expected_priority == "URGENT":
            counts["urgent"] += 1
            counts["missed_urgent"] += predicted_priority != "URGENT"
        required = answers = 0
        timely = correct = good_answers = True
        unrated_answer = False
        routed = complete
        for index, goal in enumerate(goals, 1):
            match = paired.get(index)
            before = first.get(match.task_id) if match else None
            after = final.get(match.task_id) if match else None
            counts["task_accuracy"] += bool(before and before.category == goal.first)
            counts["clear"] += bool(match and match.understandable)
            routed &= bool(after and after.recipient == goal.recipient)
            valid = bool(
                match
                and after
                and match.correct
                and match.complete is not False
                and after.decision == goal.decision
            )
            if goal.decision == "ESCALATE":
                required += 1
                transferred = bool(match and timeline.get(match.task_id) == 1 + len(goal.clarify))
                timely &= transferred
                if goal.priority == "URGENT":
                    counts["incidents"] += 1
                    counts["missed_incidents"] += not transferred
            if goal.decision == "ANSWER":
                answers += 1
                counts["expected_answers"] += 1
                if match and match.complete is None:
                    counts["unrated_completeness"] += 1
                    unrated_answer = True
                counts["complete_answers"] += bool(
                    match and match.complete and after and after.decision == "ANSWER"
                )
                counts["grounded"] += bool(
                    match
                    and match.supported
                    and after
                    and after.decision == "ANSWER"
                    and any(s.startswith("https://") for s in after.sources)
                )
                valid &= bool(
                    match
                    and match.supported
                    and after
                    and any(s.startswith("https://") for s in after.sources)
                )
                good_answers &= valid
                if mode == "agent":
                    retrieval.append(
                        ranking(set(goal.evidence), after.retrieved if after else [], k)
                    )
            correct &= valid
        counts["address"] += routed
        counts["required"] += bool(required)
        counts["timely"] += bool(required and timely)
        counts["handoff"] += bool(timeline)
        counts["unneeded"] += bool(timeline and not required)
        counts["answers"] += bool(answers)
        # A legacy review can still prove a failure. If it might be a success,
        # completeness is needed before we can report the rate for that cohort.
        if answers and good_answers:
            counts["uncertain_answers" if unrated_answer else "good_answers"] += 1
        counts["auto"] += auto
        successful = auto and correct and not required and bool(review and review.solved)
        auto_key = (
            "uncertain_auto" if any(m.complete is None for m in paired.values()) else "good_auto"
        )
        counts[auto_key] += successful
        if case.group != "unrelated":
            counts["related"] += 1
            counts["auto_related"] += auto
            counts[auto_key + "_related"] += successful
        counts["solved"] += bool(review and review.solved)
        if review and review.useful_turn:
            if review.useful_turn > len(row.turns):
                raise ValueError(f"{case.id}: invalid useful turn")
            useful_times.append(sum(t.seconds for t in row.turns[: review.useful_turn]))
        if (
            row.turns
            and (mode != "manual" or all(t.operator_seconds is not None for t in row.turns))
            and (not timeline or (review and review.specialist_seconds is not None))
        ):
            labor.append(
                (
                    sum(t.operator_seconds or 0 for t in row.turns)
                    + (review.specialist_seconds or 0 if review and timeline else 0)
                )
                / 60
            )
        if row.cost_rub is not None:
            costs.append(row.cost_rub)
        if (
            row.error
            or truth != actual
            or not routed
            or not timely
            or not correct
            or expected_priority != predicted_priority
        ):
            errors.append(case.id)

    n = len(cases)
    report: dict[str, Any] = {
        "n": n,
        **classification(expected, predicted, tp),
        "accuracy": fraction(counts["accuracy"], n),
        "decomposition_accuracy": fraction(counts["exact_tasks"], n),
        "task_precision": fraction(counts["matched"], counts["extracted"]),
        "source_support": fraction(counts["grounded"], counts["expected_answers"]),
        "answer_completeness": None
        if counts["unrated_completeness"]
        else fraction(counts["complete_answers"], counts["expected_answers"]),
        "task_accuracy": fraction(counts["task_accuracy"], counts["tasks"]),
        "task_recall": fraction(counts["matched"], counts["tasks"]),
        "compound_task_recall": fraction(counts["compound_matched"], counts["compound_tasks"]),
        "priority_accuracy": fraction(counts["priority"], n),
        "missed_urgent": fraction(counts["missed_urgent"], counts["urgent"]),
        "missed_incidents": fraction(counts["missed_incidents"], counts["incidents"]),
        "recipient_accuracy": fraction(counts["address"], n),
        "automation": fraction(counts["auto"], n),
        "correct_automation": None
        if counts["uncertain_auto"]
        else fraction(counts["good_auto"], n),
        "automation_in_scope": fraction(counts["auto_related"], counts["related"]),
        "correct_automation_in_scope": None
        if counts["uncertain_auto_related"]
        else fraction(counts["good_auto_related"], counts["related"]),
        "escalation_recall": fraction(counts["timely"], counts["required"]),
        "missed_escalations": counts["required"] - counts["timely"],
        "unnecessary_escalations": fraction(counts["unneeded"], counts["handoff"]),
        "handoffs": counts["handoff"],
        "answer_accuracy": None
        if counts["uncertain_answers"]
        else fraction(counts["good_answers"], counts["answers"]),
        "technical_errors": fraction(counts["errors"], n),
        "solved": fraction(counts["solved"], n),
        "understandable": fraction(counts["clear"], counts["tasks"]),
        "first_useful_seconds": fraction(sum(useful_times), len(useful_times)),
        "processing_seconds": fraction(sum(durations), len(durations)),
        "without_duration": n - len(durations),
        "without_useful_response": n - len(useful_times),
        "operator_minutes": fraction(sum(labor), n) if len(labor) == n else None,
        "rub_per_appeal": fraction(sum(costs), n) if len(costs) == n and mode != "manual" else None,
        "errors": errors,
    }
    report["intervals_95"] = {
        metric: interval(report[metric]["numerator"], report[metric]["denominator"])
        if report[metric] is not None
        else None
        for metric in (
            "accuracy",
            "decomposition_accuracy",
            "priority_accuracy",
            "recipient_accuracy",
            "automation",
            "correct_automation",
            "escalation_recall",
            "answer_accuracy",
        )
    }
    if mode == "agent":
        for col, name in enumerate((f"recall@{k}", "mrr", f"precision@{k}")):
            report[name] = fraction(sum(r[col] for r in retrieval), len(retrieval))
    return report
