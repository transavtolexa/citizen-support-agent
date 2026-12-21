"""Export safe CSV aggregates and an SVG chart. Never publish raw logs or job IDs."""

import argparse
import csv
import json
import math
import re
from pathlib import Path
from typing import Any

RESULTS = Path(__file__).resolve().parents[2] / "tmp_docs/checks/load"
TITLES = {
    "nominal": "Штатный",
    "tune": "Настройка",
    "high": "Повышенный",
    "stress": "Стрессовый",
    "burst": "Всплеск",
    "smoke": "Проверка",
}
SERVICES = ("frontend", "api", "worker", "db", "prometheus", "grafana", "driver")
Row = dict[str, Any]


def summarize(result: Row, metadata: Row, stats: list[Row]) -> Row:
    counts = result["counts"]
    sent, ok = counts["sent"], counts.get("ok", 0)
    if result["planned"] != sent + counts.get("dropped", 0):
        raise ValueError("Submission count mismatch")
    samples = result["samples"]
    provider = result["provider"]
    row: Row = {
        "profile": result["name"],
        "workers": metadata["worker_parallelism"],
        "started_utc": metadata["started_utc"],
        "api_image": metadata["images"]["api"],
        "chunks": result["index"],
        "seconds": result["duration"],
        "elapsed_s": result["elapsed"],
        "streams_min": int(min(s["streams"] for s in samples)),
        "streams_max": int(max(s["streams"] for s in samples)),
        "target_per_s": result["rps"] or None,
        "planned": result["planned"],
        "sent": sent,
        "dropped": counts.get("dropped", 0),
        "accepted": counts.get("200", 0),
        "delivered": ok,
        "rejected_429": counts.get("429", 0),
        "other_errors": sent - ok - counts.get("429", 0),
        "errors_pct": result["errors_pct"],
        "accepted_per_s": result["accepted_per_s"],
        "delivered_per_s": result["useful_per_s"],
        "recovery_s": result["recovery_s"],
        "sql_calls": result["sql"]["calls"],
        "sql_mean_ms": result["sql_mean_ms"],
        "vector_lookups": int(provider["load_vector_lookups_total"]),
        "cache_hits": int(result["cache_hits"]),
        "generation_calls": int(provider.get("llm_count", 0)),
        "generation_s": round(provider.get("llm_sum", 0), 2),
        "embedding_calls": int(provider.get("embedding_count", 0)),
        "embedding_s": round(provider.get("embedding_sum", 0), 2),
    }
    for metric in ("jobs", "pending", "slots", "connections"):
        row[metric + "_max"] = max(s[metric] for s in samples)
    for metric in (
        "accepted",
        "reply",
        "queue",
        "history",
        "guide",
        "compound",
        "rag",
        "launch_lag",
    ):
        for key in ("p50", "p95", "p99", "max"):
            row[f"{metric}_{key}_ms"] = result["timings"].get(metric, {}).get(key)
    for key in ("cpu", "mib"):
        for service in SERVICES:
            row[f"{service}_{key}_max"] = max(
                (s["resources"][service][key] for s in stats if service in s["resources"]),
                default=None,
            )
        row[f"stack_{key}_max"] = round(
            max(sum(resource[key] for resource in s["resources"].values()) for s in stats), 2
        )
    return row


def chart(runs: list[tuple[Row, list[Row]]]) -> str:
    """Compare throughput and rejection rates. Each queue sparkline spans its full run."""
    height = 146 + len(runs) * 84
    rate = max(1, math.ceil(max(row["delivered_per_s"] for row, _ in runs)))
    limit = max(120, max(row["jobs_max"] for row, _ in runs))
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="{height}" viewBox="0 0 1040 {height}">',
        "<title>Испытания локального стенда с имитацией API</title>",
        '<rect width="100%" height="100%" fill="#fff"/>',
        '<g font-family="Arial, sans-serif" fill="#122849" font-size="16">',
        '<text x="24" y="36" font-size="23" font-weight="bold">Доставка ответов и нагрузка на очередь</text>',
        '<text x="24" y="63" fill="#41536e">Изолированный стенд • имитация Cloud.ru • в очереди учтены выполняемые задания</text>',
        '<text x="24" y="99">Профиль</text>',
        f'<text x="261" y="99">Ответы/с · 0–{rate}</text>',
        '<text x="510" y="99">Без ответа</text>',
        f'<text x="648" y="99">Очередь во времени · 0–{limit}</text>',
        '<text x="943" y="99">Пик</text>',
    ]
    for i, (row, samples) in enumerate(runs):
        y = 116 + i * 84
        count = row["delivered_per_s"]
        err = row["errors_pct"]
        peak = row["jobs_max"]
        title = TITLES[row["profile"]]
        t = row["elapsed_s"]
        points = " ".join(
            f"{648 + 263 * s['at'] / t:.1f},{y + 60 - 46 * s['jobs'] / limit:.1f}" for s in samples
        )
        svg += [
            f'<path d="M24 {y}H1016" stroke="#d7e3ef"/>',
            f'<text x="24" y="{y + 30}" font-weight="bold">{title}</text>',
            f'<text x="24" y="{y + 55}" font-size="14" fill="#41536e">{row["workers"]} задач параллельно · {t:.1f} с</text>',
            f'<rect x="261" y="{y + 28}" width="152" height="17" rx="3" fill="#eaf1fa"/>',
            f'<rect x="261" y="{y + 28}" width="{152 * count / rate:.2f}" height="17" rx="3" fill="#1260d7"/>',
            f'<text x="425" y="{y + 42}">{count:.2f}</text>',
            f'<text x="511" y="{y + 42}" fill="{"#ae2829" if err else "#116652"}">{err:.2f}%</text>',
            f'<rect x="648" y="{y + 14}" width="263" height="46" fill="#f3f7fc"/>',
            f'<polyline points="{points}" stroke="#225ca8" stroke-width="2" fill="none"/>',
            f'<text x="943" y="{y + 42}">{peak}</text>',
        ]
    return "\n".join([*svg, "</g></svg>", ""])


def export(labels: list[str], directory: Path) -> None:
    runs = []
    for label in labels:
        if not re.fullmatch(r"[a-z][a-z0-9]{0,20}-[a-z]+", label):
            raise ValueError("Use the profile prefix and name, e.g. a-nominal")
        result = json.loads((directory / f"{label}.json").read_text())
        metadata = json.loads((directory / f"{label}.metadata.json").read_text())
        stats = [
            json.loads(line) for line in (directory / f"{label}.stats").read_text().splitlines()
        ]
        runs.append((summarize(result, metadata, stats), result["samples"]))
    svg = chart(runs)
    with (directory / "measurements.csv").open("w", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(runs[0][0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(row for row, _ in runs)
    (directory / "profiles.svg").write_text(svg)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", nargs="+")
    export(parser.parse_args().labels, RESULTS)
