"""Development-only relevance labels. A document hit alone need not support an answer."""

import re
from dataclasses import dataclass

from citizen_support.core.schemas import Source
from evaluation.schema import Case

# Anchors identify supporting text independently of source offsets and chunk sizes.
_ANCHORS = {
    "letter": r"регистрируются в течение 3 дней",
    "complaint": r"до принятия.{0,50}решения.{0,50}дополнительные документы",
    "ndfl": r"183 календарных дней.{0,45}12 следующих подряд",
    "refund": r"валюте Российской Федерации",
    "registration": r"предъявляется только документ",
    "account": r"законными представителями.{0,150}полномочи",
    "property": r"гараж, машино-место",
    "purchase": r"без отделки",
    "transport": r"снятие транспортного.{0,170}до 15-го.{0,160}не учитывается",
    "treatment": r"страховой организации.{0,110}лицензии",
    "education": r"сестры в возрасте до 24 лет по очной",
}
_VARIANTS = {
    "a4a2d655ea": r"описью вложения",
    "3be969e8cc": r"заказным письмом.{0,100}заверенные",
    "f54f22accb": r"сообщение об отказе в возврате",
}


@dataclass(frozen=True)
class Probe:
    key: str
    question: str
    category: str
    document: str
    anchor: str
    year: int | None = None

    def supports(self, source: Source) -> bool:
        return self.document == source.document_id and bool(
            re.search(self.anchor, " ".join(source.excerpt.split()), re.I)
        )


def development(data: bytes) -> list[Probe]:
    probes = []
    for line in data.splitlines():
        case = Case.model_validate_json(line)
        if case.group != "reference" or len(case.tasks) != 1 or not case.tasks[0].evidence:
            continue
        task = case.tasks[0]
        (doc,) = task.evidence
        anchor = _VARIANTS.get(case.id) or _ANCHORS[doc]
        year = re.search(r"\b20\d\d\b", case.prompt)
        probes.append(
            Probe(case.id, case.prompt, task.category, doc, anchor, int(year[0]) if year else None)
        )
    return probes


EXTRA = [
    Probe(
        "card",
        "Куда обратиться за регистрационной картой для входа в личный кабинет ФНС?",
        "ACCOUNT",
        "account",
        "карту вы можете лично|карты.{0,35}выдают в инспекциях",
    ),
    Probe(
        "date",
        "До какого дня в 2026 году надо оплатить имущественные налоги за 2025 год по уведомлению?",
        "PROPERTY",
        "notification_2026",
        "1 декабря 2026",
        2025,
    ),
    Probe(
        "online",
        "В каком сервисе физлицу заполнить и отправить 3-НДФЛ дистанционно?",
        "NDFL",
        "declaration_online",
        "личн.{0,6} кабинет",
    ),
    Probe(
        "sports",
        "Что запросить у спортклуба для подтверждения расходов за 2024 год?",
        "TAX_DEDUCTION",
        "sport",
        "справку об оплате физкультурно",
        2024,
    ),
    Probe(
        "appointment",
        "Как через интернет выбрать время приёма в инспекции?",
        "APPEALS",
        "appointment",
        "для записи на приём",
    ),
    Probe(
        "inn",
        "В каком сервисе проверить присвоенный мне ИНН?",
        "INN",
        "inn",
        "сервис ФНС .Узнать ИНН",
    ),
]
