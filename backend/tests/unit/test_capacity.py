"""Capacity calculations use only synthetic cases and temporary ledgers."""

import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

import pytest

from citizen_support.integrations import budget
from citizen_support.integrations.cloud import Usage
from evaluation import dataset
from evaluation.experiments import protocol
from evaluation.experiments.automatic import cost
from evaluation.experiments.checkpoint import Checkpoint
from evaluation.metrics import capacity
from evaluation.schema import Case, Goal, Result, Turn

PRIVATE = "synthetic-free-text"


@pytest.fixture
def ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(dataset, "ROOT", tmp_path)
    goal = Goal(
        category="OUT_OF_SCOPE",
        subcategory="OUTSIDE",
        recipient=None,
        priority="NORMAL",
        priority_reason=PRIVATE,
        intent=PRIVATE,
        decision="OUT_OF_SCOPE",
        facts=[PRIVATE],
    )
    dev = tmp_path / "dev.jsonl"
    protocol.write(
        dev,
        [
            Case(
                id=f"temporary-{i}", family=PRIVATE, group="unrelated", prompt=PRIVATE, tasks=[goal]
            )
            for i in range(3)
        ],
    )
    protocol.save(
        tmp_path / "manifest.json",
        {"dev": {"sha256": dataset.digest(dev), "groups": {"unrelated": 3}}},
    )
    return tmp_path / "charges.sqlite"


def _trial(ledger: Path, name: str = "trial", *, foreign=False) -> Path:
    path = ledger.parent / name
    (path / "manual").mkdir(parents=True)
    corpus = path / "manual" / "corpus.jsonl"
    protocol.write(corpus, [{"private": PRIVATE}])
    spec = dict(
        split="dev",
        variant="full",
        demo=False,
        source="historical-code",
        run_id=name,
        llm=budget.GPT,
        embedding=f"test:{budget.QWEN}:float:1024:v1",
        prices=budget.TARIFFS,
        dataset=dataset.digest(ledger.parent / "dev.jsonl"),
        corpus=dataset.digest(corpus),
        knowledge="revision",
    )
    protocol.save(path / "run.json", spec)
    checkpoint = Checkpoint(path, "agent", ledger, name)
    checkpoint.initialize()
    turn = Turn(user=PRIVATE, tasks=[], seconds=1.5)
    for i, delays in enumerate(((1000,), (500, 2000), (1500,))):
        checkpoint.start(i)
        if i == 0:
            ticket = budget.reserve(ledger, budget.QWEN)
            budget.settle(ledger, ticket, 50, 0, 100)
        if i == 1 and foreign:
            ticket = budget.reserve(ledger, budget.GPT)
            budget.settle(ledger, ticket, 777, 42, 3)
        for ms in delays:
            ticket = budget.reserve(ledger, budget.GPT)
            budget.settle(ledger, ticket, 10, 3, ms)
        n = len(delays)
        usage = Usage(
            llm_calls=n,
            embedding_calls=int(i == 0),
            metered_calls=n + int(i == 0),
            input_tokens=10 * n,
            output_tokens=3 * n,
            embedding_tokens=50 if i == 0 else 0,
        )
        record = Result(
            id=f"temporary-{i}",
            turns=[turn] * n if i < 2 else [],
            error=PRIVATE if i == 2 else None,
            usage=asdict(usage),
            cost_rub=cost(usage, budget.TARIFFS),
        )
        line = (record.model_dump_json() + "\n").encode()
        with checkpoint.partial.open("ab") as output:
            output.write(line)
        checkpoint.complete(i, line)
    checkpoint.partial.rename(path / "agent.jsonl")
    return path


def test_cli_summary_counts_failed_first_messages_and_leaves_the_ledger_untouched(
    ledger: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    # Earlier unrelated activity must not pollute the selected accounting windows.
    budget.reserve(ledger, budget.GPT)
    runs = [_trial(ledger, "run-one"), _trial(ledger, "run-two")]
    before = dataset.digest(ledger)
    monkeypatch.setattr(sys, "argv", ["capacity", "--ledger", str(ledger), *map(str, runs)])
    capacity.main()
    stdout = capsys.readouterr().out
    assert dataset.digest(ledger) == before
    assert all(
        v not in stdout for v in (PRIVATE, "temporary", "run-one", "historical-code", str(ledger))
    )
    summary = json.loads(stdout)
    assert summary["messages"] == 8 and summary["appeals"] == 6 and summary["technical_errors"] == 2
    assert summary["embedding"]["calls"] == 2 and summary["embedding"]["mean_ms"] == 100
    assert summary["llm"]["median_ms"] == summary["llm"]["mean_ms"] == 1250
    assert summary["llm"]["calls_per_message"] == 1
    api = summary["all"]
    assert api["calls"] == 10 and api["total_ms"] == 10200
    assert api["median_ms"] == 1000 and api["p95_ms"] == api["max_ms"] == 2000
    assert api["mean_slots"] == {"2": 2.55, "10": 12.75, "30": 38.25}
    assert api["minimum_slots"] == {"2": 3, "10": 13, "30": 39}
    assert api["slots_at_70_percent"] == {"2": 4, "10": 19, "30": 55}
    assert capacity._stats(list(range(1, 21)), 1)["p95_ms"] == 19
    assert capacity._stats([], 1)["mean_ms"] is None


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE trial_progress SET active=1",
        "UPDATE trial_progress SET amount=2",
        "UPDATE trial_progress SET mode='chat'",
        "UPDATE trial_progress SET sha='broken'",
        "UPDATE trial_progress SET spec='broken'",
        "UPDATE trial_progress SET charges='broken'",
        "INSERT INTO trial_progress SELECT 'other',mode,spec,amount,active,sha,last,charges FROM trial_progress",
        "UPDATE charges SET actual=NULL WHERE id=2",
        "UPDATE charges SET elapsed_ms=-1 WHERE id=3",
        "UPDATE charges SET prompt=prompt+1 WHERE id=4",
        "UPDATE charges SET completion=completion+1 WHERE id=5",
        "UPDATE charges SET model='other' WHERE id=1",
    ],
)
def test_bad_provenance_or_usage_is_rejected(ledger: Path, statement: str) -> None:
    path = _trial(ledger)
    with closing(sqlite3.connect(ledger)) as db, db:
        db.execute(statement)
    with pytest.raises(capacity.CapacityError):
        capacity.report(ledger, [path])


@pytest.mark.parametrize(
    "patch",
    [
        {"split": "control"},
        {"demo": True},
        {"variant": "no_guides"},
        {"source": "other"},
        {"dataset": "changed"},
        {"llm": "other"},
        {"prices": [1, 2, 3]},
    ],
)
def test_incompatible_runs_rejected_before_results(ledger: Path, patch: dict) -> None:
    first, second = _trial(ledger, "a"), _trial(ledger, "b")
    spec = second / "run.json"
    spec.write_text(json.dumps(json.loads(spec.read_text()) | patch))
    with pytest.raises(capacity.CapacityError, match="eligible|Incompatible"):
        capacity.report(ledger, [first, second])


def test_duplicates_ambiguity_foreign_charges_and_missing_ledger(ledger: Path) -> None:
    path = _trial(ledger)
    with pytest.raises(capacity.CapacityError, match="Duplicate"):
        capacity.report(ledger, [path, path])
    other = ledger.parent / "absent.sqlite"
    with pytest.raises(sqlite3.OperationalError):
        capacity.report(other, [path])
    assert not other.exists()
    with pytest.raises(capacity.CapacityError, match="usage"):
        capacity.report(ledger, [_trial(ledger, "mixed", foreign=True)])
    file = path / "agent.jsonl"
    rows = file.read_text().splitlines()
    file.write_text(rows[0] + "\n")
    with pytest.raises(capacity.CapacityError, match="Incomplete"):
        capacity.report(ledger, [path])
    rows[1] = json.dumps(json.loads(rows[1]) | {"error": "unknown partial attempt"})
    file.write_text("\n".join(rows) + "\n")
    with pytest.raises(capacity.CapacityError, match="Uncertain"):
        capacity.report(ledger, [path])
