import csv
import json
from pathlib import Path
from xml.etree import ElementTree

import pytest

from tests.load.report import export


def test_export_writes_only_aggregates_and_valid_svg(tmp_path: Path) -> None:
    data = {
        "name": "burst",
        "counts": {"sent": 6, "200": 3, "ok": 2, "429": 3},
        "planned": 6,
        "samples": [
            {"at": 0, "streams": 6, "jobs": 3, "pending": 2, "slots": 1, "connections": 10},
            {"at": 5, "streams": 6, "jobs": 0, "pending": 0, "slots": 0, "connections": 11},
        ],
        "provider": {"load_vector_lookups_total": 1},
        "cache_hits": 1,
        "index": 10,
        "duration": 0,
        "elapsed": 5,
        "rps": 0,
        "errors_pct": 66.667,
        "accepted_per_s": None,
        "useful_per_s": 0.4,
        "recovery_s": 5,
        "sql": {"calls": 31},
        "sql_mean_ms": 1.4,
        "timings": {"accepted": {"p95": 50}},
        "private": "do-not-export",
    }
    stats = [
        {"resources": {"api": {"cpu": 11, "mib": 21}, "db": {"cpu": 7, "mib": 19}}},
        {"resources": {"api": {"cpu": 6, "mib": 25}, "db": {"cpu": 8, "mib": 9}}},
    ]
    metadata = {"worker_parallelism": 12, "started_utc": "test", "images": {"api": "abc"}}
    (tmp_path / "a-burst.json").write_text(json.dumps(data))
    (tmp_path / "a-burst.metadata.json").write_text(json.dumps(metadata))
    (tmp_path / "a-burst.stats").write_text("\n".join(map(json.dumps, stats)))
    export(["a-burst"], tmp_path)
    with (tmp_path / "measurements.csv").open() as fp:
        row = next(csv.DictReader(fp))
    assert row["stack_cpu_max"] == "18" and row["stack_mib_max"] == "40"
    assert row["rejected_429"] == "3" and row["other_errors"] == "1"
    assert row["accepted_p95_ms"] == "50" and row["accepted_p99_ms"] == ""
    assert "private" not in row
    root = ElementTree.parse(tmp_path / "profiles.svg").getroot()
    assert "Всплеск" in "".join(root.itertext())
    assert "do-not-export" not in "".join(root.itertext())


def test_export_refuses_paths_outside_results(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        export(["../x-burst"], tmp_path)
