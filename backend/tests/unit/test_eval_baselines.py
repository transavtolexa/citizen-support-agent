import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from citizen_support.agent.workflow import Progress
from citizen_support.core.privacy import REDACTED
from citizen_support.core.schemas import Task
from citizen_support.integrations import cloud
from evaluation.baselines import chat, manual
from evaluation.dataset import dataset
from evaluation.experiments import automatic
from evaluation.experiments.dialogue import FIELDS, clean, next_reply
from evaluation.schema import Answer, Case, Turn


def demo_case() -> Case:
    return next(
        c for c in dataset("dev") if c.family == "dev-sister" and c.group == "clarification"
    )


def question() -> Answer:
    return Answer(
        task_id=1,
        category="TAX_DEDUCTION",
        subcategory="EDUCATION",
        priority="NORMAL",
        priority_reason="Нет риска",
        recipient="DEDUCTIONS",
        decision="CLARIFY",
        escalation_reason=None,
        reply="За кого вы платили?",
        summary="Вычет",
        sources=[],
    )


def test_same_user_script_and_nonmatching_questions() -> None:
    c = demo_case()
    t = Turn(user=c.prompt, seconds=1, tasks=[clean(question())])
    reply = c.tasks[0].clarify[0].reply
    assert next_reply(c, [t]) == reply
    t.tasks[0].reply = "В каком году?"
    assert next_reply(c, [t]) == "Не знаю."
    assert next_reply(c, [t, t, t]) is None
    assert {
        d.slot
        for item in dataset("control") + dataset("dev")
        for task in item.tasks
        for d in task.clarify
    } <= set(FIELDS)


def test_manual_transcript_validation_and_nonresponse(tmp_path: Path) -> None:
    c = demo_case()
    path = tmp_path / "work.jsonl"
    one = manual.HumanTurn(user=c.prompt, tasks=[question()], seconds=3.0, operator_seconds=2.0)
    item = manual.Submission(id=c.id, turns=[one])
    path.write_text(item.model_dump_json())
    rows, pending = manual.collect([c, dataset("dev")[0]], path)
    assert rows[-1].error == "missing"
    assert pending == [{"id": c.id, "user": c.tasks[0].clarify[0].reply}]
    item.turns.append(one)
    path.write_text(item.model_dump_json())
    with pytest.raises(ValueError, match="wrong user"):
        manual.collect([c], path)


async def test_plain_chat_never_gets_private_gold_or_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    c = demo_case()
    c.prompt += " ИНН 000000000000"
    answer = question().model_copy(
        update={
            "decision": "ANSWER",
            "reply": "Ответ",
            "sources": ["https://service.nalog.ru/inn.do?secret=1"],
        }
    )
    generate = AsyncMock(
        side_effect=[chat.ChatResponse(tasks=[question()]), chat.ChatResponse(tasks=[answer])]
    )
    monkeypatch.setattr(cloud, "generate", generate)
    row = await automatic.run_case(c, "chat", 5, None)
    assert row.error is None and len(row.turns) == 2
    assert REDACTED in row.turns[0].user and "secret" not in row.model_dump_json()
    assert generate.await_count == 2
    for call in generate.await_args_list:
        system, prompt, schema = call.args
        assert schema is chat.ChatResponse
        assert not any(
            word in prompt
            for word in ("000000000000", c.id, c.tasks[0].facts[0], "retrieved", "evidence")
        )
        assert set(json.loads(prompt)) == {"user", "history"}
        assert "https://" not in system
    assert row.turns[1].user == c.tasks[0].clarify[0].reply


async def test_timeout_keeps_earlier_handoff_and_hides_provider_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = Task(
        task_id=1,
        summary="Инцидент",
        category="ACCOUNT",
        subcategory="INCIDENT",
        recipient="TECH_SUPPORT",
        priority="URGENT",
        priority_reason="Утечка",
        decision="ESCALATE",
        requires_human=True,
        escalation_reason="Инцидент",
        reply="Обратитесь в поддержку",
    )

    async def fail(*args: object, progress: Progress) -> list[Task]:
        await progress("handoff", [item])
        raise TimeoutError("sensitive provider text")

    monkeypatch.setattr(automatic, "respond", fail)
    row = await automatic.run_case(demo_case(), "agent", 2, None)
    assert row.error == "TimeoutError" and "sensitive" not in row.model_dump_json()
    assert row.turns[0].tasks[0].sources == [automatic.SUPPORT.url]


def test_cost_needs_provider_metering_and_rates() -> None:
    usage = cloud.Usage(
        llm_calls=2,
        embedding_calls=1,
        metered_calls=3,
        input_tokens=1000,
        output_tokens=200,
        embedding_tokens=30,
    )
    assert automatic.cost(usage, None) is None
    assert automatic.cost(usage, (1, 2, 3)) == pytest.approx(0.00149)
    usage.llm_calls += 1
    assert automatic.cost(usage, (1, 2, 3)) is None
