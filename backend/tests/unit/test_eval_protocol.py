"""Small synthetic fixtures test file exchange only. They are never published as measurements."""

import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr

from citizen_support.core.config import settings
from evaluation.dataset import dataset, read_rows
from evaluation.experiments import protocol, review
from evaluation.schema import Match, Prediction, Result, Review, Turn


@pytest.fixture
def prepared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    run = tmp_path / "test"
    monkeypatch.setattr(settings, "llm_api_key", SecretStr(""))
    monkeypatch.setattr(settings, "embedding_api_key", SecretStr(""))
    protocol._package(run, "dev", dataset("dev"), "revision", [], None)
    return run


def test_manual_package_hides_reference_and_cannot_overwrite(prepared: Path) -> None:
    questions = [
        json.loads(line)
        for line in (prepared / "manual" / "questions.jsonl").read_text().splitlines()
    ]
    assert len(questions) == 36
    assert all(set(q) == {"id", "user"} for q in questions)
    assert protocol.manifest(prepared)["demo"] is True
    with pytest.raises(FileExistsError):
        protocol._package(prepared, "dev", dataset("dev"), "revision", [], None)
    with pytest.raises(ValueError):
        protocol.directory("../escape")


async def test_real_experiments_never_substitute_a_demo(prepared: Path) -> None:
    with pytest.raises(ValueError, match="real keys"):
        await protocol.automatic(prepared, "agent")
    assert not (prepared / "agent.jsonl").exists()


async def test_automatic_capture_checks_corpus_and_output_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = tmp_path / "fixture"
    monkeypatch.setattr(settings, "llm_api_key", SecretStr("test-only-key"))
    monkeypatch.setattr(settings, "embedding_api_key", SecretStr("test-only-key"))
    c = dataset("dev")[0]
    monkeypatch.setattr(protocol, "snapshot", AsyncMock(return_value=("rev", [])))
    monkeypatch.setattr(protocol, "dataset", lambda _: [c])
    monkeypatch.setattr(
        protocol,
        "run_case",
        AsyncMock(return_value=Result(id=c.id, turns=[], error="TimeoutError")),
    )
    await protocol.prepare(run, "dev", None)
    assert "test-only-key" not in (run / "run.json").read_text()
    await protocol.automatic(run, "chat")
    row = read_rows(run / "chat.jsonl", Result)[0]
    assert row.id == c.id and row.error == "TimeoutError"
    with pytest.raises(FileExistsError):
        await protocol.automatic(run, "chat")
    monkeypatch.setattr(protocol, "snapshot", AsyncMock(side_effect=[("rev", []), ("changed", [])]))
    with pytest.raises(ValueError, match="changed"):
        await protocol.automatic(run, "agent")
    assert (run / "agent.partial").exists() and not (run / "agent.jsonl").exists()


def test_manual_import_blinding_and_judgment_integrity(prepared: Path) -> None:
    c = dataset("dev")[0]
    task = Prediction(
        task_id=1,
        category="APPEALS",
        subcategory="APPEAL",
        recipient="CITIZEN_APPEALS",
        summary="Пример",
        priority="NORMAL",
        priority_reason="Нет риска",
        decision="ANSWER",
        reply="Ответ",
        sources=["https://www.nalog.gov.ru/"],
        escalation_reason=None,
        retrieved=["letter"],
    )
    raw = prepared / "participant.jsonl"
    protocol.write(
        raw,
        [
            {
                "id": c.id,
                "turns": [
                    {
                        "user": c.prompt,
                        "tasks": [task.model_dump(exclude={"retrieved"})],
                        "seconds": 2,
                        "operator_seconds": 1,
                    }
                ],
            }
        ],
    )
    assert protocol.import_human(prepared, raw, preview=True) == []
    protocol.import_human(prepared, raw, preview=False)
    assert len(read_rows(prepared / "manual.jsonl", Result)) == 36
    turn = Turn(user=c.prompt, seconds=1, tasks=[task])
    result = Result(id=c.id, turns=[turn], usage={"llm_calls": 1})
    for name in ("chat", "agent"):
        protocol.write(prepared / f"{name}.jsonl", [result])
    review.blind(prepared, ["chat", "agent", "manual"])
    packet = [
        json.loads(line) for line in (prepared / "review" / "items.jsonl").read_text().splitlines()
    ]
    assert len(packet) == 3
    assert len({row["blind_id"] for row in packet}) == 3
    assert all(set(row) == {"blind_id", "turns", "reference"} for row in packet)
    assert packet[0]["turns"] == packet[1]["turns"] == packet[2]["turns"]
    assert "retrieved" not in packet[0]["turns"][0]["tasks"][0]
    ratings = prepared / "ratings.jsonl"
    protocol.write(
        ratings,
        [
            Review(
                blind_id=row["blind_id"],
                matches=[
                    Match(goal=1, task_id=1, correct=False, supported=False, understandable=True)
                ],
                useful_turn=None,
                solved=False,
            )
            for row in packet
        ],
    )
    metrics = review.report(prepared, ratings)["metrics"]
    assert metrics["manual"]["all"]["automation"]["numerator"] == 0
    assert metrics["agent"]["all"]["n"] == 36
    assert metrics["agent"]["all"]["technical_errors"]["numerator"] == 35
    assert metrics["chat"]["all"]["correct_automation"]["numerator"] == 0
    (prepared / "agent.jsonl").write_text("")
    with pytest.raises(ValueError, match="changed"):
        review.report(prepared, ratings)


def test_container_without_git_uses_image_revision(tmp_path, monkeypatch):
    from citizen_support.integrations import budget

    def no_git(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(protocol.subprocess, "run", no_git)
    monkeypatch.setattr(settings, "llm_model", budget.GPT)
    monkeypatch.setattr(settings, "cloud_ledger_file", tmp_path / "ledger")
    monkeypatch.setenv("APP_REVISION", "a" * 40)
    path = tmp_path / "fixture"
    protocol._package(path, "dev", dataset("dev"), "rev", [], None)
    spec = protocol.manifest(path)
    assert spec["git"] == "a" * 40
    assert spec["max_attempts"] == 1 and spec["max_output_tokens"] == 4096
    assert spec["max_length_repairs"] == 1
    assert spec["reasoning_effort"] == "low"
    assert spec["repair_reasoning_effort"] == "minimal"
    monkeypatch.setattr(settings, "llm_model", "GigaChat/GigaChat-4-37B-A3")
    other = tmp_path / "alternative"
    protocol._package(other, "dev", dataset("dev"), "rev", [], None)
    alternative = protocol.manifest(other)
    assert alternative["max_length_repairs"] == 0
    assert alternative["reasoning_effort"] is alternative["repair_reasoning_effort"] is None


async def test_ablation_and_controls_are_fenced(tmp_path, monkeypatch):
    from citizen_support.integrations import budget

    run = tmp_path / "test"
    monkeypatch.setattr(settings, "llm_model", budget.GPT)
    monkeypatch.setattr(settings, "llm_api_key", SecretStr("fake"))
    monkeypatch.setattr(settings, "embedding_api_key", SecretStr("fake"))
    monkeypatch.setattr(settings, "cloud_ledger_file", tmp_path / "ledger")
    mock = AsyncMock(return_value=("rev", []))
    monkeypatch.setattr(protocol, "snapshot", mock)
    with pytest.raises(ValueError, match="development data"):
        await protocol.prepare(run, "control", budget.TARIFFS, variant="lexical")
    mock.assert_not_awaited()
    c = dataset("dev")[0]
    monkeypatch.setattr(protocol, "dataset", lambda _: [c])
    await protocol.prepare(run, "dev", budget.TARIFFS, variant="lexical")
    for edit in ({"max_length_repairs": 0}, {"reasoning_effort": "minimal"}):
        with pytest.raises(ValueError, match="configuration changed"):
            protocol.check_configuration(run, protocol.manifest(run) | edit)
    with pytest.raises(ValueError, match="only apply"):
        await protocol.automatic(run, "chat")
    attempt = AsyncMock(return_value=Result(id=c.id, turns=[], error="CloudError"))
    monkeypatch.setattr(protocol, "run_case", attempt)
    with pytest.raises(ValueError, match="reservation"):
        await protocol.automatic(run, "agent")
    assert attempt.await_args.kwargs["variant"] == "lexical"
    assert (run / "agent.partial").exists() and not (run / "agent.jsonl").exists()
    spec = protocol.manifest(run) | {"variant": "full", "split": "control"}
    with pytest.raises(FileNotFoundError):
        protocol.check_configuration(run, spec)
    monkeypatch.setattr(protocol, "validate_audit", lambda split, path: None)
    protocol.write(run / "manual.jsonl", [Result(id=c.id, turns=[], error="missing")])
    with pytest.raises(ValueError, match="manual arm"):
        protocol.check_configuration(run, spec)
