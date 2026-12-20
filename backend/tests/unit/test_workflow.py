import pytest
from pydantic import SecretStr

from citizen_support.agent import workflow
from citizen_support.agent.evidence import Claim, Proposal, Verdict, validate
from citizen_support.core.schemas import Source, Task

REFERENCE = Source(
    source_id="ref",
    document_id="inn",
    section="",
    version="1",
    curated=True,
    url="https://service.nalog.ru/inn.do",
    title="Узнать ИНН",
    excerpt="Откройте сервис «Узнать ИНН» на сайте ФНС.",
)


def test_claim_attribution() -> None:
    claim = Claim(text=REFERENCE.excerpt, source_id="ref", quote=REFERENCE.excerpt)
    answer = Proposal(complete=True, conflict=False, claims=[claim])
    check = Verdict(supported=[True], applicable=True, complete=True, conflict=False)
    assert validate(answer, check, [REFERENCE]).status == "READY"
    assert validate(answer, check, []).status == "UNAVAILABLE"
    check.complete = False
    assert validate(answer, check, [REFERENCE]).status == "PARTIAL"
    check.conflict = True
    assert validate(answer, check, [REFERENCE]).status == "UNAVAILABLE"
    check.conflict = False
    for invalid in ("Откройте https://example.com", "Введите ИНН в чате", "Заплатите 50 руб."):
        claim.text = invalid
        assert validate(answer, check, [REFERENCE]).status == "UNAVAILABLE"
    claim.text = REFERENCE.excerpt
    claim.quote = "Произвольная неподтверждённая цитата"
    assert validate(answer, check, [REFERENCE]).status == "UNAVAILABLE"


async def test_mixed_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    stages = []

    async def report(stage: str, tasks: list[Task]) -> None:
        stages.append(stage)

    async def lookup(task: Task, demo: bool) -> list[Source]:
        return [REFERENCE] if task.category == "INN" else []

    monkeypatch.setattr(workflow, "retrieve", lookup)
    monkeypatch.setattr(workflow.settings, "llm_api_key", SecretStr(""))
    tasks = await workflow.respond(
        "Как узнать свой ИНН? Какие документы нужны для вычета? Почему мне не перечислили деньги по заявлению?",
        [],
        [],
        progress=report,
        message_id=1,
    )
    assert stages == ["handoff", "searching", "verifying"]
    assert [t.decision for t in tasks] == ["ANSWER", "CLARIFY", "ESCALATE"]
    reply, sources, choices = workflow.compose(tasks)
    assert REFERENCE.excerpt in reply and sources == [REFERENCE] and "Не знаю" in choices
    follow = await workflow.respond("За обучение", tasks, [], message_id=2)
    assert follow[1].message_ids == [1, 2] and follow[2] == tasks[2]
    missing = await workflow.respond("За себя в 2025 году", follow, [])
    assert missing[1].requires_human and missing[1].draft.text is None


async def test_emergencies_bypass_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workflow.settings, "llm_api_key", SecretStr("dummy"))
    for message in ["Соедините с оператором", "Вижу чужие документы в личном кабинете"]:
        tasks = await workflow.respond(message, [], [])
        assert tasks[0].requires_human
    assert workflow.compose(tasks)[1] == [workflow.SUPPORT]
