"""Deterministic citizen simulator, shared by all three treatments."""

import re
from urllib.parse import unquote, urlsplit

from citizen_support.core.privacy import REDACTED, mask
from citizen_support.core.schemas import Citation
from evaluation.schema import Answer, Case, Prediction, Turn

# An unknown question must not unlock all hidden details of a scenario.
FIELDS = {
    "access": r"вход|доступ|восстанов|госуслуг|парол|способ|почт",
    "age": r"возраст|сколько лет|лет реб",
    "asset": r"жиль[ёя]|имуществ|комнат|объект|недвижим|квартир|вид налог",
    "date": r"дат[уаы]|когд|числ|день",
    "document": r"документ|обращени|форм[аеуы]|уведомлени|номер|выписк|заявлени|жалоб|како[ей]",
    "expense": r"расход|вид|тип|како[йме]|за что|трат|опла|вычет|процент|лекарств",
    "income": r"источник|доход|удержа|зарплат|резидент|арендатор",
    "order": r"поряд[ко]|очер[её]д|по сч[её]ту|котор|сколько.{0,12}дет|перв|втор",
    "ownership": r"прав[оеа]|договор|собствен|аренд",
    "payment": r"уин|способ|средств|субсид|маткапи|господдерж|поддержк|чем|плат[её]ж",
    "problem": r"где|что|ошиб|случ|како|проблем|трудност|не получ|уточнит",
    "purpose": r"как|что|цель|зачем|уточн|возврат|пом[оа]|вычет|переплат|вопрос|хотит",
    "recipient": r"кого|кому|кто|чь[еиёю]|для|сам[иа]|себя|родст|возраст|реб[ёе]н|платил",
    "region": r"регион|субъект|област|территор|адрес|насел[её]н|город|муницип",
    "sign": r"знак|сальдо|положительн|отрицательн|минус",
    "treatment": r"вид|услуг|дорогостоя|трат|лекарств|медикамент|лечени|расход",
    "year": r"год|период|когда|дат[уаы]",
}


def next_reply(case: Case, turns: list[Turn]) -> str | None:
    if not turns:
        return mask(case.prompt)
    if len(turns) >= 3:
        return None
    questions = [t.reply for t in turns[-1].tasks if t.decision == "CLARIFY"]
    if not questions:
        return None
    previous = [turn.user for turn in turns[1:]]
    answers = []
    for goal in case.tasks:
        for detail in goal.clarify:
            if any(detail.reply in t for t in previous):
                continue
            if any(re.search(FIELDS[detail.slot], q, re.I) for q in questions):
                answers.append(detail.reply)
            break
    return mask(" ".join(answers) or "Не знаю.")


def safe_source(value: str) -> str:
    try:
        # Keep official citations, but strip query parameters and anchors from untrusted input.
        parsed = urlsplit(value)
        # Keep numeric IDs of articles, never propagate a free-text query to another turn.
        path = unquote(parsed.path)
        if REDACTED in mask(re.sub(r"/[0-9]{6,8}/", "/", path)):
            return "[данные скрыты]"
        url = parsed._replace(query="", fragment="").geturl()
        return Citation.official(url)
    except ValueError:
        return "[неофициальная ссылка]"


def clean(task: Answer, retrieved: list[str] | None = None) -> Prediction:
    """Apply the same data minimization before saving a human or model response."""
    return Prediction(
        task_id=task.task_id,
        category=task.category,
        subcategory=mask(task.subcategory),
        recipient=task.recipient,
        priority=task.priority,
        priority_reason=mask(task.priority_reason),
        decision=task.decision,
        summary=mask(task.summary),
        reply=mask(task.reply),
        escalation_reason=mask(task.escalation_reason) if task.escalation_reason else None,
        sources=[safe_source(s) for s in task.sources],
        retrieved=retrieved or [],
    )
