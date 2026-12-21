"""Portable, static exports. Only fixed labels and numeric aggregates are rendered."""

import csv
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .store import Data

MODES = {"manual": "Вручную", "chat": "Чат с LLM", "agent": "Агент"}
LABELS = {
    "accuracy": "Точность классификации",
    "macro_f1": "Macro-F1",
    "priority_accuracy": "Верный приоритет",
    "recipient_accuracy": "Верный адресат",
    "automation": "Автоматизация",
    "correct_automation": "Корректная автоматизация",
    "escalation_recall": "Полнота обязательных передач",
    "answer_accuracy": "Корректность ответов",
    "answer_completeness": "Полнота ответов",
}


def _rows(data: Data) -> Iterator[tuple[Any, ...]]:
    for mode, summary in data.items():
        for group, metrics in {"all": summary["all"], **summary["groups"]}.items():
            for field, values in metrics.items():
                if field == "classification":
                    for category, scores in values.items():
                        for score, value in scores.items():
                            yield (
                                mode,
                                group,
                                category,
                                score,
                                value["value"],
                                value["numerator"],
                                value["denominator"],
                                None,
                                None,
                            )
                elif isinstance(values, dict) and "value" in values:
                    bounds = metrics.get("intervals_95", {}).get(field) or (None, None)
                    yield (
                        mode,
                        group,
                        "",
                        field,
                        values["value"],
                        values["numerator"],
                        values["denominator"],
                        *bounds,
                    )
                elif values is None or isinstance(values, (int, float)):
                    yield (mode, group, "", field, values, None, None, None, None)


def charts(path: Path, data: Data) -> None:
    with (path / "report.csv").open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(
            [
                "mode",
                "group",
                "category",
                "metric",
                "value",
                "numerator",
                "denominator",
                "low_95",
                "high_95",
            ]
        )
        writer.writerows(_rows(data))
    height = 116 + len(LABELS) * (42 + len(data) * 27)
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="820" height="{height}" viewBox="0 0 820 {height}">',
        "<title>Сравнение режимов обработки обращений</title>",
        '<rect width="100%" height="100%" fill="white"/>',
        '<g font-family="Arial, sans-serif" fill="#162f54" font-size="15">',
        '<text x="24" y="34" font-weight="bold" font-size="21">Сравнение режимов обработки обращений</text>',
        '<text x="24" y="60">Общая выборка. Прочерк означает отсутствие данных.</text>',
    ]
    y = 72
    for field, label in LABELS.items():
        y += 34
        svg.append(f'<text x="24" y="{y}" font-weight="bold">{label}</text>')
        for mode, item in data.items():
            y += 27
            metric = item["all"][field]
            value = metric["value"] if isinstance(metric, dict) else metric
            color = {"manual": "#627391", "chat": "#019198", "agent": "#0d5be8"}[mode]
            caption = "—" if value is None else f"{100 * value:.1f} %".replace(".", ",")
            svg.append(f'<text x="24" y="{y}">{MODES[mode]}</text>')
            if value is not None:
                svg.extend(
                    [
                        f'<rect x="148" y="{y - 13}" width="532" height="14" rx="4" fill="#e7edf8"/>',
                        f'<rect x="148" y="{y - 13}" width="{532 * value:.2f}" height="14" rx="4" fill="{color}"/>',
                    ]
                )
            svg.append(f'<text x="784" y="{y}" text-anchor="end">{caption}</text>')
        y += 8
    svg.append("</g></svg>")
    (path / "report.svg").write_text("\n".join(svg))
