"""Generate comparable, aggregate-only CSV and SVG from completed dev arms."""

import argparse
import csv
import math
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from evaluation.dataset import dataset, digest
from evaluation.experiments.automatic import System
from evaluation.experiments.protocol import manifest
from evaluation.experiments.review import read_results
from evaluation.metrics.preliminary import preview

type Row = dict[str, Any]
MODES: tuple[System, ...] = ("chat", "agent")
GROUPS = {
    "full": "Агент",
    "chat": "Обычный чат",
    "no_guides": "Без справок",
    "lexical": "Без векторов",
}
COLUMNS = [
    "accuracy",
    "macro_f1",
    "task_count_accuracy",
    "compound_count_accuracy",
    "compound_total",
    "topic_accuracy",
    "priority_accuracy",
    "missed_urgent",
    "urgent_total",
    "recipient_accuracy",
    "decision_accuracy",
    "routing_tuple_accuracy",
    "mandatory_recall",
    "mandatory_total",
    "missed_escalations",
    "handoffs",
    "extra_handoffs",
    "unnecessary_escalations",
    "automation",
    "automation_in_scope",
    "in_scope_total",
    "single_retrieval_n",
    "single_recall_at_5",
    "single_precision_at_5",
    "single_mrr",
    "errors",
    "timed",
    "mean_seconds",
    "median_seconds",
    "cost_rub",
    "rub_per_appeal",
    "answer_accuracy",
    "correct_automation",
]


def summarize(runs: Sequence[Path]) -> list[Row]:
    """Rows identify immutable results by hash. Keep replications separate."""
    cases = dataset("dev")
    ids = {c.id for c in cases}
    rows: list[Row] = []
    baseline = None
    for index, path in enumerate(runs, 1):
        spec = manifest(path)
        if spec["split"] != "dev" or spec["demo"]:
            raise ValueError("Only real development runs can be compared")
        identity = [
            spec[k] for k in ("dataset", "knowledge", "corpus", "llm", "embedding", "prices")
        ]
        if baseline is not None and baseline != identity:
            raise ValueError("Inputs, model or tariffs differ")
        baseline = identity
        seen = False
        for mode in MODES:
            target = path / f"{mode}.jsonl"
            if not target.is_file():
                continue
            seen = True
            results = read_results(path, mode, ids)
            if set(results) != ids:
                raise ValueError("Incomplete development arm")
            metrics = preview(cases, results, mode)
            usage: Counter[str] = Counter()
            missing = 0
            for item in results.values():
                calls = item.usage.get("llm_calls", 0) + item.usage.get("embedding_calls", 0)
                metered = item.usage.get("metered_calls")
                if metered is None or min(item.usage.values()) < 0 or metered > calls:
                    raise ValueError("Invalid provider accounting")
                if metered < calls and item.cost_rub is not None:
                    raise ValueError("Unknown usage cannot have a price")
                missing += calls - metered
                usage.update(item.usage)
            # A resumed run can be complete even if the provider omitted usage
            # on a failed request. Keep the error in the metrics and blank totals.
            durations = sorted(
                sum(t.seconds for t in r.turns) for r in results.values() if r.turns and not r.error
            )
            turns = sum(len(r.turns) for r in results.values())
            rows.append(
                dict(
                    trial=index,
                    commit=spec["git"],
                    source=spec["source"],
                    corpus=spec["corpus"],
                    dataset=spec["dataset"],
                    knowledge=spec["knowledge"],
                    result=digest(target),
                    mode=mode,
                    variant=spec.get("variant", "full") if mode == "agent" else "chat",
                    max_output=spec["max_output_tokens"],
                    n=metrics["n"],
                    turns=turns,
                    llm_calls=usage["llm_calls"],
                    embedding_calls=usage["embedding_calls"],
                    unmetered_calls=missing,
                    **{
                        k: None if missing else usage[k]
                        for k in ("input_tokens", "output_tokens", "embedding_tokens")
                    },
                    micro_precision=metrics["micro_precision"]["value"],
                    micro_recall=metrics["micro_recall"]["value"],
                    **{k: metrics[k] for k in COLUMNS},
                    **{
                        f"{name}_95_{side}": bounds[i] if bounds else None
                        for name, bounds in metrics["intervals_95"].items()
                        for i, side in enumerate(("low", "high"))
                    },
                    p95_seconds=durations[math.ceil(0.95 * len(durations)) - 1]
                    if durations
                    else None,
                )
            )
        if not seen:
            raise ValueError("No complete mode in experiment")
    if not rows:
        raise ValueError("At least one experiment is required")
    return rows


def chart(rows: list[Row]) -> str:
    fields = [
        ("accuracy", "Категории"),
        ("decision_accuracy", "Решения"),
        ("automation", "Автоматизация"),
    ]
    height = 142 + 43 * len(rows)
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="950" height="{height}" viewBox="0 0 950 {height}">',
        "<title>Автоматические показатели на выборке разработки</title>",
        '<rect width="100%" height="100%" fill="white"/>',
        '<g font-family="Arial,sans-serif" fill="#192d50" font-size="15">',
        '<text x="20" y="31" font-size="22" font-weight="bold">Предварительная проверка на выборке разработки</text>',
        f'<text x="20" y="59">В каждой строке {rows[0]["n"]} обращений. Правильность текстов требует независимой оценки.</text>',
        '<text x="20" y="96" font-weight="bold">Серия и режим</text>',
    ]
    for j, (_, label) in enumerate(fields):
        lines.append(f'<text x="{265 + j * 228}" y="96" font-weight="bold">{label}</text>')
    for i, row in enumerate(rows):
        y = 131 + i * 43
        variant = row["variant"]
        color = {"full": "#155BCE", "chat": "#067969"}.get(variant, "#657A98")
        lines.append(f'<text x="20" y="{y}">{int(row["trial"])}. {GROUPS[variant]}</text>')
        for j, (key, _) in enumerate(fields):
            x = 265 + j * 228
            value = float(row[key])
            pct = f"{100 * value:.1f}".replace(".", ",")
            lines.extend(
                [
                    f'<rect x="{x}" y="{y - 13}" width="130" height="14" rx="4" fill="#eaf0fa"/>',
                    f'<rect x="{x}" y="{y - 13}" width="{130 * value:.2f}" height="14" rx="4" fill="{color}"/>',
                    f'<text x="{x + 195}" y="{y}" text-anchor="end">{pct} %</text>',
                ]
            )
    return "\n".join([*lines, "</g></svg>"])


def export(paths: Sequence[Path], output: Path) -> None:
    rows = summarize(paths)
    graph = chart(rows)
    output.mkdir(parents=True, exist_ok=False)
    with (output / "development.csv").open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (output / "development.svg").write_text(graph)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    export(args.paths, args.output)
