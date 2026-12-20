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

    async def lookup(task: Task, demo: bool, guide: str | None = None) -> list[Source]:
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


async def test_batch_isolation_and_cloud_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    from citizen_support.agent.evidence import Proposals, Verdicts
    from citizen_support.agent.planning import local_plan
    from citizen_support.agent.policy import Plan
    from citizen_support.integrations import cloud

    calls = []
    question = "Как узнать ИНН? Как подать декларацию?"

    async def lookup(task: Task, demo: bool, guide: str | None = None) -> list[Source]:
        assert not demo
        return [REFERENCE.model_copy(update={"source_id": str(task.task_id)})]

    async def generate(system, prompt, schema):
        calls.append(schema)
        assert "123456789012" not in prompt
        if schema is Plan:
            return Plan(intents=local_plan(question, []))
        requests = json.loads(prompt)
        if schema is Proposals:
            assert len(requests) == 2
            # The second answer illegally reuses the first task's citation.
            return Proposals.model_validate(
                {
                    "answers": [
                        {
                            "task_id": uid,
                            "claims": [
                                {
                                    "text": REFERENCE.excerpt,
                                    "source_id": "1",
                                    "quote": REFERENCE.excerpt,
                                }
                            ],
                            "complete": True,
                            "conflict": False,
                        }
                        for uid in (2, 1)
                    ]
                }
            )
        assert schema is Verdicts and len(requests) == 1
        return Verdicts.model_validate(
            {
                "answers": [
                    {
                        "task_id": 1,
                        "supported": [True],
                        "applicable": True,
                        "complete": True,
                        "conflict": False,
                    }
                ]
            }
        )

    monkeypatch.setattr(workflow, "retrieve", lookup)
    monkeypatch.setattr(workflow.settings, "llm_api_key", SecretStr("dummy"))
    monkeypatch.setattr(cloud, "generate", generate)
    tasks = await workflow.respond(question, [], ["Гражданин: ИНН 123456789012"])
    assert calls == [Plan, Proposals, Verdicts]
    assert [t.decision for t in tasks] == ["ANSWER", "ESCALATE"]
    assert tasks[1].draft.text is None


async def test_unsafe_cloud_question_is_never_published(monkeypatch: pytest.MonkeyPatch) -> None:
    from citizen_support.agent.planning import local_plan
    from citizen_support.agent.policy import Plan
    from citizen_support.integrations import cloud

    async def generate(system, prompt, schema):
        [intent] = local_plan("Хочу вернуть налог", [])
        intent.question = "Пришлите паспорт и ваш ИНН?"
        return Plan(intents=[intent])

    monkeypatch.setattr(workflow.settings, "llm_api_key", SecretStr("dummy"))
    monkeypatch.setattr(cloud, "generate", generate)
    [task] = await workflow.respond("Хочу вернуть налог", [], [])
    assert task.requires_human and task.question is None and "паспорт" not in task.reply


async def test_exact_faq_still_requires_model_analysis_and_matching_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from citizen_support.agent.planning import local_plan
    from citizen_support.agent.policy import Plan
    from citizen_support.integrations import cloud

    calls = []

    async def lookup(task: Task, demo: bool, guide: str | None = None) -> list[Source]:
        return [REFERENCE]

    async def generate(system, prompt, schema):
        calls.append(schema)
        return Plan(intents=local_plan("Как узнать свой ИНН?", []))

    monkeypatch.setattr(workflow, "retrieve", lookup)
    monkeypatch.setattr(workflow.settings, "llm_api_key", SecretStr("dummy"))
    monkeypatch.setattr(cloud, "generate", generate)
    [task] = await workflow.respond("Как узнать свой ИНН?", [], [])
    assert task.reply == REFERENCE.excerpt and task.decision == "ANSWER" and calls == [Plan]


def test_handoff_diagnostics_are_visible_only_in_the_card() -> None:
    from citizen_support.agent.planning import local_plan
    from citizen_support.agent.policy import NO_COVERAGE, REASONS, UNVERIFIED, escalate, make_task

    task = make_task(local_plan("Как войти в кабинет?", [])[0], 1)
    technical = "Номер цитаты не входит в набор фрагментов."
    escalate(task, technical)
    assert task.escalation_reason == task.draft.reason == technical
    assert workflow.compose([task])[0] == UNVERIFIED
    for reason in (NO_COVERAGE, REASONS["individual"]):
        assert escalate(task, reason).reply == reason


@pytest.mark.parametrize(
    ("first", "guide"),
    [
        ("Как войти в кабинет", "account"),
        ("Как войти в кабинет ребёнка", None),
    ],
)
async def test_independent_guide_requires_the_entire_original_clause(monkeypatch, first, guide):
    from citizen_support.agent.planning import local_plan

    routes = {}

    async def route(text, *args):
        items = local_plan(text, [])
        # A summary could lose an important condition.
        items[0].summary = "Как войти в кабинет"
        return items

    async def lookup(task, demo, guide=None):
        routes[task.subcategory] = guide
        return [workflow.SUPPORT.model_copy(update={"document_id": "account"})] if guide else []

    monkeypatch.setattr(workflow, "analyze", route)
    monkeypatch.setattr(workflow, "retrieve", lookup)
    monkeypatch.setattr(workflow.settings, "llm_api_key", SecretStr("dummy"))
    tasks = await workflow.respond(first + " и куда подать жалобу на инспекцию?", [], [])
    assert routes == {"LOGIN": guide, "COMPLAINT": None}
    assert [t.decision for t in tasks] == ["ANSWER" if guide else "ESCALATE", "ESCALATE"]
