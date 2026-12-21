import pytest

from citizen_support.agent.guides import guide_for
from citizen_support.agent.planning import local_plan
from citizen_support.agent.policy import make_task


@pytest.mark.parametrize(
    ("question", "doc"),
    [
        ("- Как войти в личный кабинет налогоплательщика?", "account"),
        ("Как войти в личный кабинет?", "account"),
        ("Как подать 3‑НДФЛ онлайн?", "declaration_online"),
        ("Как подать декларацию 3-НДФЛ через личный кабинет за 2025 год?", "declaration_online"),
        ("Как получить вычет за обучение ребёнка в 2025 году?", "education"),
        (
            "Какие документы необходимы для получения налогового вычета за лечение в 2025 году?",
            "treatment",
        ),
        ("Где проверить свой ИНН?", "inn"),
        ("Не нужен оператор, как узнать ИНН?", "inn"),
        ("Не подключайте специалиста, где проверить свой ИНН?", "inn"),
        ("Не нужен оператор, как узнать ИНН ребёнка?", None),
        ("Оператор не нужен для входа? Как узнать ИНН?", None),
        ("Как узнать, есть ли у меня задолженность по налогам?", "ens"),
        ("Как записаться на приём в налоговую инспекцию?", "appointment"),
        ("Не могу войти в личный кабинет", None),
        ("Как получить вычет за обучение ребёнка заочно в 2025 году?", None),
        ("Как получить вычет за обучение?", None),
        ("Как подать 3-НДФЛ онлайн без подписи?", None),
        ("Как получить вычет за лекарства в 2025 году?", None),
        ("Как войти в личный кабинет другого человека?", None),
        ("Как войти в личный кабинет? Сегодня истекает срок.", None),
    ],
)
def test_guide_requires_supported_whole_question(question, doc):
    task = make_task(local_plan(question, [])[0], 1)
    assert guide_for(question, task) == doc


def test_wrong_category_period_and_region_block_shortcut():
    q = "Как получить вычет за обучение ребёнка в 2025 году?"
    task = make_task(local_plan(q, [])[0], 1)
    for patch in (
        {"year": None},
        {"year": 2024},
        {"region": "Москва"},
        {"subcategory": "CHILDREN"},
        {"requires_human": True},
    ):
        assert guide_for(q, task.model_copy(update=patch)) is None


def test_missing_region_preserves_the_requested_information():
    [rate] = local_plan("Какая ставка земельного налога за 2025 год?", [])
    assert "ставку" in rate.question and "льготу" not in rate.question


@pytest.mark.parametrize(
    "question",
    ["Можно ли заплатить налог за другого человека?", "Как уплатить налоги за родственника?"],
)
def test_payment_for_someone_else_has_specific_guidance(question):
    task = make_task(local_plan(question, [])[0], 1)
    assert guide_for(question, task) == "payment_other"
    assert guide_for(question + " А по доверенности?", task) is None


def test_first_filing_can_use_instructions_but_an_unrecognized_filing_cannot():
    for text, expected in [
        ("Раньше не подавала декларацию, с чего мне начать?", "declaration"),
        ("Я никогда не подавал декларацию. Как это сделать?", "declaration"),
        ("Нашёл декларацию, которую я не подавал. Как это сделать?", None),
    ]:
        task = make_task(local_plan(text, [])[0], 1)
        assert guide_for(text, task) == expected


def test_development_guide_comparison_covers_all_categories():
    from evaluation.diagnostics import FAQ, scenarios

    topics = set()
    for name, prompt in FAQ.items():
        assert scenarios()[name] == prompt
        [intent] = local_plan(prompt, [])
        task = make_task(intent, 1)
        assert guide_for(prompt, task)
        topics.add(task.category)
    assert len(topics) == 7
