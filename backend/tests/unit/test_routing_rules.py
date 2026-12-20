import pytest

from citizen_support.agent.planning import local_plan
from citizen_support.agent.policy import has_incident, make_task


@pytest.mark.parametrize(
    ("routine", "incident"),
    [
        (
            "Я раньше не подавал декларацию, с чего начать?",
            "В кабинете появилась декларация, которую я не подавал",
        ),
        (
            "Я никогда не подавал декларацию. Как это сделать?",
            "Декларация подана от моего имени, я её не подавал",
        ),
        (
            "Никогда не оформлял вычет за обучение, с чего начать?",
            "Появился вычет, который я не оформлял",
        ),
        ("Как оплатить чужой налог?", "Я увидела чужую справку"),
        ("Можно ли заплатить налог за другого человека?", "Пришли данные другого человека"),
        ("Не входил в кабинет несколько лет", "Пришло уведомление о входе, но я не входил"),
        ("Не отправляла документы через кабинет", "В ЛК кто-то отправил заявление"),
        ("Как получить доступ в кабинет?", "Посторонний получил доступ в мой кабинет"),
        ("Раньше не оформляла доверенность", "Обнаружена доверенность без моего разрешения"),
    ],
)
def test_routine_and_reported_incidents(routine: str, incident: str) -> None:
    assert not has_incident(routine)
    assert all(make_task(x, 1).priority == "NORMAL" for x in local_plan(routine, []))
    assert has_incident(incident)
    [intent] = local_plan(incident, [])
    task = make_task(intent, 1)
    assert (task.priority, task.category, task.decision) == ("URGENT", "ACCOUNT", "ESCALATE")


@pytest.mark.parametrize(
    ("body", "priority"),
    [
        ("Очень срочно! Помогите подать декларацию.", "NORMAL"),
        ("Не могу войти в кабинет.", "NORMAL"),
        ("Крайний срок завтра, не могу войти в кабинет.", "HIGH"),
        ("Сегодня последний день, не могу войти после взлома.", "URGENT"),
    ],
)
def test_deadline_and_obstacle_priority(body: str, priority: str) -> None:
    assert make_task(local_plan(body, [])[0], 1).priority == priority
