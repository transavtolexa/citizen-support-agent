"""Recognize self-contained procedural questions covered by a reviewed FNS guide."""

import re

from citizen_support.core.schemas import Task

_DEDUCTION = (
    r"(?:как (?:оформить|получить|заявить) (?:налоговый |социальный )?вычет"
    r"|какие документы (?:нужны|необходимы) для (?:получения |оформления )?"
    r"(?:социального |налогового )?вычета)"
)
_PERIOD = r" (?:за |в )?(20\d\d)(?: год[ау]?| г)?"
# Full matches only. Any extra condition (e.g. a deadline, exception or dispute)
# needs independent retrieval and verification.
_GUIDES = {
    ("INN", "LOOKUP"): ("inn", r"(?:как|где) (?:узнать|проверить|найти) (?:свой )?инн"),
    ("ACCOUNT", "LOGIN"): (
        "account",
        r"как (?:войти|зайти|получить доступ) в (?:личный кабинет|лк)"
        r"(?: налогоплательщика| физического лица| для физических лиц)?(?: фнс| на сайте фнс)?",
    ),
    ("NDFL", "DECLARATION"): (
        "declaration_online",
        r"(?:как|где) (?:заполнить и )?(?:подать|отправить|заполнить|сдать)"
        r" (?:декларацию (?:по форме )?)?3 ?ндфл"
        r" (?:онлайн|через (?:личный кабинет|лк)(?: налогоплательщика| фнс)?|в личном кабинете)"
        rf"(?:{_PERIOD})?",
    ),
    ("PAYMENTS_AND_REFUNDS", "PAYMENT"): (
        "payment",
        r"как (?:заплатить|оплатить|уплатить) налог(?:и)? онлайн",
    ),
    ("PAYMENTS_AND_REFUNDS", "DEBT"): (
        "ens",
        r"как (?:узнать|проверить) (?:есть ли у меня )?задолженность по налогам",
    ),
    ("PROPERTY", "NOTIFICATION"): (
        "notification",
        r"где (?:найти|посмотреть) налоговое уведомление",
    ),
    ("APPEALS", "APPOINTMENT"): (
        "appointment",
        r"как записаться на прием в (?:налоговую инспекцию|налоговую|фнс|ифнс)",
    ),
    ("TAX_DEDUCTION", "EDUCATION"): (
        "education",
        _DEDUCTION + r" за (?:свое обучение|обучение (?:своего )?ребенка)" + _PERIOD,
    ),
    ("TAX_DEDUCTION", "TREATMENT"): (
        "treatment",
        _DEDUCTION + r" за (?:лечение|медицинские услуги)" + _PERIOD,
    ),
}


def guide_for(text: str, task: Task) -> str | None:
    route = _GUIDES.get((task.category, task.subcategory))
    if not route or task.region or task.requires_human or task.reply or task.rounds:
        return None
    document, pattern = route
    words = " ".join(re.findall(r"\w+", text.casefold().replace("ё", "е")))
    words = re.sub(r"^(?:подскажите )?(?:пожалуйста )?", "", words)
    match = re.fullmatch(pattern, words)
    if not match:
        return None
    year = match.groups()[0] if match.groups() else None
    if task.year != (int(year) if year else None):
        return None
    # The DB enforces the document's effective dates, including its last review year.
    return document
