"""Fresh synthetic dialogues, including cases with misleading search expansions."""

from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr

from citizen_support.agent import workflow
from citizen_support.agent.planning import analyze, local_plan
from citizen_support.agent.policy import make_task
from citizen_support.integrations import cloud
from citizen_support.retrieval import search


@pytest.mark.parametrize(
    ("text", "route"),
    [
        ("Мне бы свой ИНН узнать", "INN"),
        ("Подскажи, как воити в ЛК", "ACCOUNT"),
        ("А куда отправлять деклорацию?", "NDFL"),
        ("Учёба дочери, социальный вычет за 2024 год", "TAX_DEDUCTION"),
        ("Как оплачивать налог на землю?", "PROPERTY"),
        ("Хочу проверить сальдо ЕНС", "PAYMENTS_AND_REFUNDS"),
        ("Куда направлять жалобу?", "APPEALS"),
    ],
)
def test_conversational_topics(text, route):
    [item] = local_plan(text, [])
    assert item.category == route


@pytest.mark.parametrize(
    ("question", "reply", "topic"),
    [
        (
            "Условия вычета за обучение за 2024 год?",
            "За брата. Важны возраст и форма обучения.",
            "EDUCATION",
        ),
        ("Мой объект — это имущество для налога?", "Например, гараж.", "PROPERTY"),
        ("Можно дополнить мои материалы?", "Это документы к жалобе.", "COMPLAINT"),
        (
            "Какое условие вычета за квартиру прописывают в договоре?",
            "Затраты на отделку.",
            "PURCHASE",
        ),
        ("Как направить декларацию без интернета?", "Через представителя.", "DECLARATION"),
        ("Как забрать возврат от налоговой?", "Это переплата по ЕНС.", "REFUND"),
    ],
)
async def test_filled_slot_retains_original_scope(monkeypatch, question, reply, topic):
    old = make_task(local_plan(question, [])[0], 7)
    assert old.decision == "CLARIFY"
    old.facts = "альтернативный поисковый запрос"
    mock = AsyncMock(side_effect=AssertionError("redundant planner"))
    monkeypatch.setattr(cloud, "generate", mock)
    [intent] = await analyze(reply, [old], [question, old.reply], False)
    assert (intent.action, intent.continues, intent.subcategory) == ("search", 7, topic)
    assert "альтернативный" not in intent.query and reply.strip(".") in intent.query
    assert question[:-1] in intent.query


async def test_new_request_and_incident_take_precedence():
    old = make_task(local_plan("Вычет за обучение за 2025 год?", [])[0], 1)
    parts = local_plan("За себя. Где узнать ИНН?", [old])
    assert [p.continues for p in parts] == [1, None]
    result = await analyze("За себя. Кто-то вошёл в мой кабинет!", [old], [], False)
    assert any(p.action == "incident" for p in result)


async def test_unclear_goal_has_two_different_questions_then_handoff():
    tasks = []
    replies = []
    for msg in ("А это куда?", "В налоговую", "Пока непонятно"):
        [intent] = await analyze(msg, tasks, replies, False)
        tasks = workflow.assemble([intent], tasks, None)
        assert len(tasks) == 1
        replies.append(tasks[0].reply)
    assert tasks[0].requires_human and tasks[0].rounds == 2
    assert len(set(replies)) == 3


async def test_card_and_handoff_do_not_require_provider(monkeypatch):
    monkeypatch.setattr(workflow.settings, "llm_api_key", SecretStr("dummy"))
    lookup = AsyncMock(return_value=[])
    monkeypatch.setattr(search, "search", lookup)
    monkeypatch.setattr(
        cloud, "generate", AsyncMock(side_effect=AssertionError("unexpected planning"))
    )
    [personal] = await workflow.respond("Проверьте мой платёж, он не поступил", [], [])
    assert personal.requires_human and lookup.await_count == 1
    assert lookup.await_args.kwargs["curated_only"] and "платёж" not in lookup.await_args.args[0]


@pytest.mark.parametrize("sensitive", [True, False])
async def test_residency_detail_cannot_switch_registration_to_income(monkeypatch, sensitive):
    from citizen_support.agent.policy import Plan

    message = "Куда подойти, чтобы встать на учёт при отсутствии места жительства?"
    [wrong] = local_plan("Как платят НДФЛ?", [])
    wrong.action = "individual" if sensitive else "search"
    monkeypatch.setattr(cloud, "generate", AsyncMock(return_value=Plan(intents=[wrong])))
    [result] = await analyze(message, [], [], False)
    if sensitive:
        assert result.action == "individual"
    else:
        assert result.subcategory == "REGISTRATION" and result.category == "INN"


def test_one_link_for_multiple_paragraphs_preserves_both_in_the_draft():
    from evaluation.experiments.automatic import original

    task = make_task(local_plan("Как войти в кабинет?", [])[0], 1)
    task.decision = "ANSWER"
    task.reply = "Пример ответа"
    task.draft.sources = [
        workflow.SUPPORT,
        workflow.SUPPORT.model_copy(update={"source_id": "different"}),
    ]
    assert workflow.compose([task])[1] == [workflow.SUPPORT]
    assert original(task).sources == [workflow.SUPPORT.url]
    assert len(task.draft.sources) == 2
