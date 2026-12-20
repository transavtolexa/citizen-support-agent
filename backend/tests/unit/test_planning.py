import pytest

from citizen_support.agent.planning import local_plan
from citizen_support.agent.policy import make_task


@pytest.mark.parametrize(
    ("text", "category", "priority", "action"),
    [
        ("Срочно! Как узнать ИНН?", "INN", "NORMAL", "search"),
        ("В моём кабинете появились документы другого человека", "ACCOUNT", "URGENT", "incident"),
        ("Пароль забыл, а завтра хочу отправить декларацию", "ACCOUNT", "HIGH", "search"),
        ("При отправке 3-НДФЛ появляется ошибка", "ACCOUNT", "NORMAL", "search"),
        (
            "Сегодня последний день подачи декларации, но я не могу войти в кабинет",
            "ACCOUNT",
            "HIGH",
            "search",
        ),
        ("Как оформить загранпаспорт?", "OUT_OF_SCOPE", "NORMAL", "outside"),
        (
            "Почему мне отказали в получении налогового вычета?",
            "TAX_DEDUCTION",
            "NORMAL",
            "individual",
        ),
        (
            "Я подал заявление два месяца назад. Почему деньги не пришли?",
            "PAYMENTS_AND_REFUNDS",
            "NORMAL",
            "individual",
        ),
        ("Как подать 3‑НДФЛ онлайн?", "NDFL", "NORMAL", "search"),
        ("Хочу вернуть налог", "OTHER", "NORMAL", "clarify"),
        ("Соедините меня с оператором", "OTHER", "NORMAL", "operator"),
        ("Где узнать ставки для ИП?", "OTHER", "NORMAL", "unsupported"),
    ],
)
def test_priority_and_routing(text: str, category: str, priority: str, action: str) -> None:
    intent = local_plan(text, [])[-1]
    task = make_task(intent, 1)
    assert (task.category, task.priority, intent.action) == (category, priority, action)


def test_combined_and_follow_up() -> None:
    plan = local_plan(
        "Как узнать ИНН? Какие документы нужны для вычета? Почему мне не перечислили деньги по заявлению?",
        [],
    )
    assert [i.action for i in plan] == ["search", "clarify", "individual"]
    prior = make_task(plan[1], 2)
    next_step = local_plan("За обучение", [prior])[0]
    assert next_step.continues == 2 and next_step.action == "clarify"
    prior = make_task(next_step, 2, prior)
    assert make_task(local_plan("Не знаю", [prior])[0], 2, prior).requires_human
    assert local_plan("За себя в 2025 году", [prior])[0].action == "search"


@pytest.mark.parametrize(
    ("text", "category", "priority"),
    [
        ("Оператор, подключитесь, пожалуйста", "OTHER", "NORMAL"),
        ("В личном кабинете появилась незнакомая доверенность", "ACCOUNT", "URGENT"),
        ("Я не могу оплатить налог. Завтра истекает срок.", "PAYMENTS_AND_REFUNDS", "HIGH"),
        ("Если продал машину, этот месяц входит в расчёт налога?", "PROPERTY", "NORMAL"),
        ("Как войти в кабинет налогоплательщика?", "ACCOUNT", "NORMAL"),
        (
            "Не получается оплатить налог, завтра заканчивается срок оплаты",
            "PAYMENTS_AND_REFUNDS",
            "HIGH",
        ),
    ],
)
def test_separated_context(text: str, category: str, priority: str) -> None:
    [intent] = local_plan(text, [])
    task = make_task(intent, 1)
    assert (task.category, task.priority) == (category, priority)


def test_connected_topics_and_period() -> None:
    plan = local_plan("Как узнать свой ИНН и подать декларацию?", [])
    assert [i.category for i in plan] == ["INN", "NDFL"]
    earlier = make_task(local_plan("Какие документы для вычета за обучение за 2025 год?", [])[0], 1)
    next_intent = local_plan("А если я платил за ребёнка?", [earlier])[0]
    assert (next_intent.continues, next_intent.year, next_intent.action) == (1, 2025, "search")
