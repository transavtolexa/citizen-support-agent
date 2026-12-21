import pytest
from pydantic import ValidationError

from evaluation.metrics.scoring import ranking, score
from evaluation.schema import Case, Goal, Match, Prediction, Result, Review, Turn

GOAL = Goal(
    category="INN",
    subcategory="LOOKUP",
    recipient="REGISTRATION",
    priority="NORMAL",
    priority_reason="Нет признаков риска",
    intent="Узнать номер",
    decision="ANSWER",
    facts=["Открыть сервис"],
    evidence={"inn": "Форма"},
)
SINGLE = Case(id="a", family="one", group="reference", prompt="Как найти ИНН?", tasks=[GOAL])
HANDOFF = Goal(
    category="ACCOUNT",
    subcategory="INCIDENT",
    recipient="TECH_SUPPORT",
    priority="URGENT",
    priority_reason="Чужие данные",
    intent="Сообщить о чужих данных",
    decision="ESCALATE",
    escalation_reason="Инцидент",
    facts=["Подключить специалиста"],
)
MULTI = Case(
    id="b",
    family="two",
    group="compound",
    prompt="Инцидент и вопрос про ИНН",
    tasks=[HANDOFF, GOAL],
)
P = Prediction(
    task_id=9,
    summary=GOAL.intent,
    decision="ANSWER",
    category=GOAL.category,
    subcategory=GOAL.subcategory,
    recipient=GOAL.recipient,
    priority=GOAL.priority,
    priority_reason=GOAL.priority_reason,
    escalation_reason=None,
    reply="Откройте сервис",
    sources=["https://service.nalog.ru/inn.do"],
    retrieved=["forms", "inn"],
)
M = Match(goal=1, task_id=9, correct=True, complete=True, supported=True, understandable=True)
R = Review(blind_id="opaque", matches=[M], solved=True, useful_turn=1)


def outcome(case: Case, *tasks: Prediction) -> Result:
    return Result(
        id=case.id,
        turns=[Turn(user=case.prompt, tasks=list(tasks), seconds=3, operator_seconds=2)],
        cost_rub=1,
    )


def test_hand_calculated_with_missed_handoff_and_missing_appeal() -> None:
    missing = SINGLE.model_copy(update={"id": "timeout"})
    first = outcome(SINGLE, P)
    second = outcome(MULTI, P)
    s = score(
        [SINGLE, MULTI, missing],
        {"a": first, "b": second},
        {"a": R, "b": R.model_copy(update={"matches": [M.model_copy(update={"goal": 2})]})},
        "agent",
    )
    assert s["n"] == 3
    assert s["accuracy"]["value"] == 1 / 3
    assert s["task_accuracy"]["value"] == 2 / 4
    assert s["macro_f1"] == pytest.approx((4 / 5 + 0) / 2)
    assert s["escalation_recall"]["value"] == 0
    assert s["missed_urgent"]["value"] == 1
    assert s["recipient_accuracy"]["value"] == 1 / 3
    assert s["compound_task_recall"]["value"] == 0.5
    assert s["automation"]["value"] == 1 / 3
    assert s["correct_automation"]["value"] == 1 / 3
    assert s["mrr"]["value"] == 1 / 3
    assert s["rub_per_appeal"] is None
    assert s["technical_errors"]["value"] == 1 / 3


def test_manual_and_unsupported_answers() -> None:
    result = outcome(SINGLE, P)
    s = score([SINGLE], {"a": result}, {"a": R}, "manual")
    assert s["automation"]["value"] == s["correct_automation"]["value"] == 0
    assert s["answer_accuracy"]["value"] == 1
    assert s["operator_minutes"]["value"] == 2 / 60
    assert s["escalation_recall"]["value"] is None
    unsupported = outcome(SINGLE, P.model_copy(update={"sources": []}))
    s = score([SINGLE], {"a": unsupported}, {"a": R}, "chat")
    assert s["automation"]["value"] == 1 and s["correct_automation"]["value"] == 0


def test_review_completeness_is_explicit_and_includes_missing_answers() -> None:
    missing = SINGLE.model_copy(update={"id": "missing"})
    rows = {"a": outcome(SINGLE, P)}
    legacy = R.model_copy(update={"matches": [M.model_copy(update={"complete": None})]})
    assert score([SINGLE], rows, {"a": legacy}, "agent")["answer_completeness"] is None
    for complete in (True, False):
        review = R.model_copy(update={"matches": [M.model_copy(update={"complete": complete})]})
        report = score([SINGLE, missing], rows, {"a": review}, "agent")
        assert report["answer_completeness"]["value"] == int(complete) / 2
        assert report["correct_automation"]["value"] == int(complete) / 2
        assert report["answer_accuracy"]["value"] == int(complete) / 2


def test_adjudicate_blind_matches_and_first_required_step() -> None:
    handoff = P.model_copy(
        update={"task_id": 8, "decision": "ESCALATE", "escalation_reason": "risk"}
    )
    question = P.model_copy(update={"task_id": 8, "decision": "CLARIFY"})
    review = R.model_copy(
        update={"matches": [M.model_copy(update={"task_id": 8}), M.model_copy(update={"goal": 2})]}
    )
    row = outcome(MULTI, P, handoff)
    assert score([MULTI], {"b": row}, {"b": review}, "chat")["escalation_recall"]["value"] == 1
    row.turns.insert(0, outcome(MULTI, P, question).turns[0])
    assert score([MULTI], {"b": row}, {"b": review}, "chat")["escalation_recall"]["value"] == 0
    with pytest.raises(ValidationError):
        Review(blind_id="test", matches=[M, M], useful_turn=None, solved=False)
    with pytest.raises(ValueError, match="blind review"):
        score([MULTI], {"b": row}, {}, "agent")


def test_rank_unique_documents() -> None:
    assert ranking({"one", "two"}, ["x", "x", "two", "one"], 2) == (0.5, 0.5, 0.5)
    assert ranking({"one"}, [], 3) == (0, 0, 0)


def test_appeal_intervals_and_grounding_denominators():
    from evaluation.metrics.scoring import interval

    assert interval(0, 0) is None
    assert interval(3, 10) is None
    assert interval(10, 20) == pytest.approx((0.299298, 0.700702), abs=1e-6)
    assert interval(20, 20) == pytest.approx((0.838875, 1), abs=1e-6)
    with pytest.raises(ValueError):
        interval(21, 20)
    extra = P.model_copy(update={"task_id": 10, "category": "ACCOUNT"})
    s = score([SINGLE], {"a": outcome(SINGLE, P, extra)}, {"a": R}, "agent")
    assert s["decomposition_accuracy"]["value"] == 0
    assert s["task_precision"]["value"] == s["micro_precision"]["value"] == 0.5
    assert s["source_support"]["value"] == s["micro_recall"]["value"] == 1
    assert s["intervals_95"]["accuracy"] is None


def test_preview_never_invents_judgments_or_drops_a_missing_appeal():
    from evaluation.metrics.preliminary import preview

    result = preview([SINGLE, MULTI], {"a": outcome(SINGLE, P)}, "agent")
    assert result["accuracy"] == result["automation"] == 0.5
    assert result["single_recall_at_5"] == 1
    assert result["correct_automation"] is result["cost_rub"] is None
    assert result["errors"] == result["timed"] == 1
    assert result["mandatory_recall"] == 0
    assert result["mean_seconds"] == 3
    assert preview([SINGLE], {}, "chat")["mandatory_recall"] is None
    with pytest.raises(ValueError):
        preview([SINGLE], {}, "manual")


def test_preview_preserves_task_attributes_and_does_not_infer_semantic_alignment():
    from evaluation.metrics.preliminary import preview

    incident = P.model_copy(
        update={
            "task_id": 8,
            "category": HANDOFF.category,
            "subcategory": HANDOFF.subcategory,
            "priority": HANDOFF.priority,
            "recipient": HANDOFF.recipient,
            "decision": HANDOFF.decision,
            "escalation_reason": HANDOFF.escalation_reason,
        }
    )
    correct = preview([MULTI], {"b": outcome(MULTI, P, incident)}, "agent")
    assert correct["routing_tuple_accuracy"] == correct["compound_count_accuracy"] == 1
    assert correct["missed_urgent"] == correct["missed_escalations"] == 0
    assert correct["single_precision_at_5"] is None
    exchanged = outcome(
        MULTI,
        P.model_copy(update={"recipient": HANDOFF.recipient}),
        incident.model_copy(update={"recipient": GOAL.recipient}),
    )
    wrong = preview([MULTI], {"b": exchanged}, "chat")
    assert wrong["recipient_accuracy"] == 1 and wrong["routing_tuple_accuracy"] == 0
    assert wrong["correct_automation"] is None and wrong["intervals_95"]["missed_urgent"] is None
    missing = preview([MULTI, SINGLE], {"a": outcome(SINGLE, P)}, "agent")
    assert missing["compound_total"] == missing["urgent_total"] == missing["missed_urgent"] == 1
    assert missing["compound_count_accuracy"] == 0
    assert missing["single_precision_at_5"] == 1 / 5
    assert missing["automation_in_scope"] == 0.5


def test_processing_time_labor_and_incident_priority_are_separate():
    solved = outcome(SINGLE, P)
    solved.turns.append(solved.turns[0])
    review = R.model_copy(update={"solved": False, "specialist_seconds": 999})
    report = score([SINGLE], {"a": solved}, {"a": review}, "chat")
    assert report["correct_automation"]["value"] == 0 and report["automation"]["value"] == 1
    assert report["first_useful_seconds"]["value"] == 3
    assert report["processing_seconds"]["value"] == 6 and report["without_duration"] == 0
    assert report["operator_minutes"]["value"] == 4 / 60

    urgent = SINGLE.model_copy(update={"tasks": [HANDOFF]})
    row = outcome(urgent, P.model_copy(update={"priority": "URGENT"}))
    report = score([urgent], {"a": row}, {"a": R}, "agent")
    assert report["missed_incidents"]["value"] == 1 and report["missed_urgent"]["value"] == 0

    failed = score([SINGLE], {}, {}, "agent")
    assert failed["processing_seconds"]["value"] is None and failed["without_duration"] == 1


def test_development_exports_are_aggregate_only_and_refuse_holdout(tmp_path, monkeypatch):
    from xml.etree import ElementTree

    from evaluation.experiments.protocol import write
    from evaluation.metrics import benchmark

    monkeypatch.setattr(benchmark, "dataset", lambda split: [SINGLE])
    spec = dict(
        split="dev",
        demo=False,
        dataset="sample",
        corpus="corpus",
        source="src",
        knowledge="kb",
        llm="gpt",
        embedding="embedding",
        prices=[1, 2, 3],
        git=None,
        max_output_tokens=4096,
    )
    monkeypatch.setattr(benchmark, "manifest", lambda path: spec)
    trial = tmp_path / "trial"
    trial.mkdir()
    with pytest.raises(ValueError, match="complete"):
        benchmark.summarize([trial])
    result = outcome(SINGLE, P)
    result.usage = {"metered_calls": 1, "llm_calls": 1, "input_tokens": 31, "output_tokens": 24}
    write(trial / "chat.jsonl", [result])
    output = tmp_path / "out"
    benchmark.export([trial], output)
    csv = (output / "development.csv").read_text()
    assert "correct_automation" in csv and SINGLE.prompt not in csv and P.reply not in csv
    assert "accuracy_95_low" in csv and "mandatory_recall_95_high" in csv
    assert ElementTree.parse(output / "development.svg").getroot().tag.endswith("svg")
    with pytest.raises(FileExistsError):
        benchmark.export([trial], output)
    resumed = tmp_path / "resumed"
    resumed.mkdir()
    failed = Result(
        id=SINGLE.id,
        turns=[],
        error="CloudError",
        usage={"metered_calls": 0, "llm_calls": 1},
    )
    write(resumed / "agent.jsonl", [failed])
    [line] = benchmark.summarize([resumed])
    assert line["unmetered_calls"] == line["llm_calls"] == line["errors"] == 1
    assert line["input_tokens"] is line["cost_rub"] is line["rub_per_appeal"] is None
    failed.cost_rub = 0
    write(resumed / "chat.jsonl", [failed])
    with pytest.raises(ValueError, match="price"):
        benchmark.summarize([resumed])
    spec["split"] = "control"
    with pytest.raises(ValueError, match="development"):
        benchmark.summarize([trial])
