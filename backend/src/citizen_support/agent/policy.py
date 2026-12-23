"""Routing and escalation are enforced by the application, including before any model call."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from citizen_support.core.schemas import ROUTES, Category, Priority, Task

type Action = Literal[
    "search",
    "clarify",
    "individual",
    "incident",
    "operator",
    "outside",
    "unsupported",
    "blocked",
    "repeat",
]


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str
    category: Category
    subcategory: str
    action: Action
    question: str
    query: str
    year: int | None
    region: str | None
    deadline: str
    obstacle: str
    continues: int | None
    related: list[int]


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intents: list[Intent]


DOCUMENTS: dict[Category, dict[str, str]] = {
    "INN": {
        "LOOKUP": "inn",
        "REGISTRATION": "registration",
        "CERTIFICATE": "registration",
        "RECORD_ERROR": "registration",
    },
    "ACCOUNT": {
        "LOGIN": "account",
        "PASSWORD": "password",
        "INCIDENT": "support",
        "TECHNICAL": "support",
    },
    "NDFL": {"DECLARATION": "declaration", "INCOME": "ndfl", "RATES": "ndfl", "FORMS": "forms"},
    "TAX_DEDUCTION": {
        "EDUCATION": "education",
        "TREATMENT": "treatment",
        "SPORT": "sport",
        "PURCHASE": "purchase",
        "CHILDREN": "children",
        "SIMPLIFIED": "simplified",
        "DEDUCTION": "deduction",
    },
    "PROPERTY": {
        "NOTIFICATION": "notification",
        "TRANSPORT": "transport",
        "LAND": "land",
        "PROPERTY": "property",
        "BENEFITS": "rates",
    },
    "PAYMENTS_AND_REFUNDS": {
        "PAYMENT": "payment",
        "ENS": "ens",
        "REFUND": "refund",
        "REFUND_DELAY": "refund",
        "DEBT": "ens",
    },
    "APPEALS": {
        "APPEAL": "appeal",
        "COMPLAINT": "complaint",
        "APPOINTMENT": "appointment",
        "CONTACTS": "address",
        "LETTER": "letter",
    },
    "OTHER": {"UNCLEAR": "", "OPERATOR": "", "UNSUPPORTED": "", "MANIPULATION": ""},
    "OUT_OF_SCOPE": {"OUT_OF_SCOPE": ""},
}

_THIRD_PARTY = r"(?:чуж\w*|друг(?:ого|ой) (?:человека|пользователя|налогоплательщика|семьи))"
_PRIVATE = (
    r"(?:данн|сведени|документ|снилс|инн|паспорт|уведомлен|деклараци|справк|кабинет|переписк)"
)
_INCIDENT = re.compile(
    rf"\b{_THIRD_PARTY}\s+(?:персональн\w* )?{_PRIVATE}|"
    rf"{_PRIVATE}\w*\s+{_THIRD_PARTY}|"
    rf"(?:вижу|видны|откры[лт]|отобража|появил|попал|доступ).{{0,45}}{_THIRD_PARTY}|"
    rf"{_PRIVATE}.{{0,35}}(?:виде?н|доступе?н|раскры|отправлен).{{0,20}}(?:посторонн|другим)|"
    r"взлом|посторонн.{0,30}(?:вход|доступ|вош|заш|данн|лиц)|утечк|"
    r"без (?:моего )?(?:согласия|ведома|разрешения)|"
    r"кто[ -]?то.{0,30}(?:вош|заш|получил доступ|оформил|изменил|подал|отправил|зарегистрировал)|"
    r"незнаком.{0,14}(?:вход|доверенност|действи|устройств)|"
    r"без меня.{0,24}(?:отправ|оформ|подал)|несанкционир|мошенни|"
    r"не мо[ийяёе] (?:данн|документ|декларац|заявлен|вход|инн)|"
    r"раскрыти[ея] (?:персональн|данных)|мо[ий].{0,30}данные.{0,25}(?:видн|доступн).{0,20}друг",
    re.I,
)
_DENIAL = re.compile(
    r"\bне (?:совершал|отправлял|подавал|оформлял|входил|заходил|подписывал|создавал|запрашивал)",
    re.I,
)
_RECORDED_EVENT = re.compile(
    r"котор\w+ (?:я |мы )?не |появил|обнаруж|увидел|вижу|висит|числит|отобража|зафиксир|"
    r"уведомлени.{0,20}(?:о входе|о подаче|о регистрации)|(?:приш[её]?л|получил).{0,25}(?:смс|код)|"
    r"от моего имени|(?:подан|отправлен|оформлен|зарегистрирован|выполнен)\w*\b",
    re.I,
)


def has_incident(text: str) -> bool:
    """A denied action needs a reported event. Inexperience alone is not an incident."""
    return bool(_INCIDENT.search(text) or _DENIAL.search(text) and _RECORDED_EVENT.search(text))


_STAFF = (
    r"(?:(?:жив|настоящ)\w+ )?(?:оп[еи]р(?:атор|тор|атр)|человек|специалист|сотрудник)(?:а|у|ом)?\b"
)
_REQUEST = re.compile(
    r"\b(?:позов(?:и|ите)|позвать|вызов(?:и|ите)|вызвать|зови(?:те)?|"
    r"приглас(?:и|ите|ить)|переда(?:й|йте|ть)|подключ(?:и|ите|ить)|"
    r"перевед(?:и|ите)|перевести|соедин(?:и|ите|ить)|дай(?:те)?|"
    r"хочу|можно|нужен|необходим|нужна помощь|нужна консультация|поговорить|связаться)"
    r"(?:[, ]+(?:пожалуйста|мне|меня|к|с|со|на|мо[йеё]|этот|обращение|вопрос|диалог|чат|"
    rf"поговорить|пообщаться|связаться|консультацию|помощь)){{0,5}}\s+{_STAFF}|"
    r"\bнужна (?:живая |помощь )?техподдержк[аи]\b|"
    rf"^{_STAFF} (?:пожалуйста )?(?:подключись|подключитесь|ответьте|помогите)\b|"
    rf"^{_STAFF}(?: пожалуйста| нужен)?$",
    re.I,
)
_NEGATION = re.compile(
    r"(?:\bне(?: (?:надо|нужно|стоит|прошу|хочу|требуется|буду|могу|получается|удаётся))?"
    r"|\bкак(?: можно)?|\bбез)\s*$",
    re.I,
)
_DECLINE_OPERATOR = re.compile(
    rf"\b(?:не (?:нужен|нужно|надо|хочу|зовите|подключайте)|без)\b[^.!?;]{{0,35}}{_STAFF}|"
    rf"\b{_STAFF}\s+не (?:нужен|нужно|надо|зовите|подключайте)",
    re.I,
)


def declines_operator(text: str) -> bool:
    return bool(_DECLINE_OPERATOR.search(text))


def requests_operator(text: str) -> bool:
    """Recognize a request with its object, not a mere reference to a person."""
    for clause in re.split(r"[;.!?\n]+|,\s*(?:но|а)\s+", text, flags=re.I):
        phrase = " ".join(clause.replace(",", " ").strip(" –—-").split())
        for request in _REQUEST.finditer(phrase):
            if not _NEGATION.search(phrase[: request.start()]):
                return True
    return False


PERSONAL = re.compile(
    r"(?:мне|меня|мой|мо[её]му).{0,35}(?:отказ|не верну|ошибочн|лишн|два инн)|"
    r"дважды спис|задво|старые сведения|оставил.{0,25}жалоб.{0,20}без рассмотрен|по моему делу|посмотрите документ|проверьте запись|почему.{0,25}отказ|(?:отказали|отказано) в вычете|"
    r"(?:деньг|выплат|возврат|плат[её]ж|переплат|перевод|оплат|вычет|средств).{0,65}(?:не (?:приш|получ|поступ|перечис|отра[зж]|зач|вернул|отобр|дош|вид|зачис)|задерж|пропал)|"
    r"(?:не (?:приш|поступ|получ|перечис|отра[зж]|зачис|верну|дош)|жду|задерж).{0,35}(?:день|денег|выплат|возврат|плат[её]ж|вычет|средств)|"
    r"проверь(?:те)?.{0,45}(?:мо|деклар|начис|плат|долг|заяв|статус|справк)|"
    r"сколько (?:мне |я )?(?:могу |мне )?(?:вернут|получу)|рассчита[йт]|посчитайте|оспарив|не соглас|требую перерасч|налог.{0,25}продан|"
    r"заблокир|(?:ошибк|расхожд|два|несколько).{0,18}(?:инн|уч[её]тн.{0,8}данн|в начислен)|"
    r"(?:мой|моего).{0,18}(?:плат[её]ж|заявлен|обращен).{0,20}(?:где|статус)|"
    r"статус моего|у меня.{0,25}(?:неверн|неправильн).{0,20}(?:инн|налог|долг)",
    re.I,
)
DEADLINE = re.compile(
    r"(?<!не )\b(?:сегодня|завтра|через (?:час|день|два дня|[12] (?:дня|час))|последний день|истекает срок|срок истекает)",
    re.I,
)
OBSTACLE = re.compile(
    r"не (?:могу|уда[её]тся|получается|работает|пускает|открывается|отправляется|проходит)|забыл|ошибк|сбой|заблокир|недоступ",
    re.I,
)
GREETING = re.compile(
    r"(?:здравствуй(?:те)?|привет|доброе утро|добрый (?:день|вечер)|спасибо(?: большое)?|благодарю|до свидания)[!., ]*",
    re.I,
)
FOLLOWUP = re.compile(
    r"^(?:(?:а |и )?(?:если|за\b|в 20\d\d|тогда|при этом|как это|что дальше|"
    r"можно (?:ли )?оба|не помог|рекомендация не помог|я уже пробовал|не получилось|снова не)|"
    r"(?:а |и )(?:как|можно|что|где)|20\d\d\b)",
    re.I,
)


def priority(text: str, intent: Intent) -> tuple[Priority, str]:
    if intent.action == "incident" or has_incident(text):
        return (
            "URGENT",
            "Возможен доступ посторонних или раскрытие данных. Нужна немедленная проверка.",
        )
    time = DEADLINE.search(text)
    barrier = OBSTACLE.search(text)
    if time and barrier:
        return (
            "HIGH",
            f"По словам гражданина, срок близок («{time[0]}»), есть препятствие («{barrier[0]}»).",
        )
    return "NORMAL", "Нет признаков инцидента или близкого срока с препятствием."


REASONS = {
    "incident": "Есть признаки возможного раскрытия данных или постороннего доступа. Не пересылайте чужие документы. Сообщите о случившемся в техническую поддержку ФНС.",
    "operator": "Вы попросили подключить оператора.",
    "individual": "Нужна индивидуальная проверка. У учебного сервиса нет доступа к вашим данным в ФНС. Специалист поможет выбрать официальный канал и следующий шаг.",
    "unsupported": "Этот налоговый вопрос выходит за рамки семи тем помощника. Уточнить дальнейшие действия поможет специалист.",
    "repeat": "Уточнений недостаточно или рекомендация не помогла. Нужна помощь специалиста.",
}
OUTSIDE = "Я консультирую физических лиц по вопросам ФНС. Могу помочь с ИНН, личным кабинетом, декларацией, вычетами, имущественными налогами, платежами и обращениями в ФНС."


UNVERIFIED = "Не удалось проверить ответ по материалам ФНС. Этот вопрос разберёт оператор."
NO_COVERAGE = "В базе нет подтверждённых сведений для указанной процедуры, периода или региона."


def public_reason(reason: str | None) -> str:
    """Keep internal evidence diagnostics out of chat, including on older appeals."""
    return (
        reason if reason and (reason in REASONS.values() or reason == NO_COVERAGE) else UNVERIFIED
    )


def escalate(task: Task, reason: str) -> Task:
    task.decision = "ESCALATE"
    task.requires_human = True
    task.escalation_reason = reason
    task.reply = public_reason(reason)
    task.question = None
    task.choices = []
    if task.draft.status == "UNAVAILABLE":
        task.draft.reason = reason
    return task


def make_task(intent: Intent, task_id: int, previous: Task | None = None) -> Task:
    level, reason = priority(intent.summary, intent)
    if level == "URGENT":
        intent.action = "incident"
        intent.category = "ACCOUNT"
        intent.subcategory = "INCIDENT"
    if previous and previous.priority == "URGENT":
        intent.category = "ACCOUNT"
        intent.subcategory = "INCIDENT"
        level, reason = previous.priority, previous.priority_reason
        intent.action = "incident"
    # Keep the internal refusal reason, but do not assign a public route to a refusal.
    # An incident, including an earlier unresolved incident, takes precedence above.
    if intent.action == "blocked":
        intent = intent.model_copy(
            update={"category": "OUT_OF_SCOPE", "subcategory": "OUT_OF_SCOPE"}
        )
    task = Task(
        task_id=task_id,
        summary=intent.summary,
        category=intent.category,
        subcategory=intent.subcategory,
        recipient=ROUTES[intent.category],
        priority=level,
        priority_reason=reason,
        decision="OUT_OF_SCOPE",
        requires_human=False,
        rounds=previous.rounds if previous else 0,
        year=intent.year,
        region=intent.region,
        related=intent.related,
        facts=intent.query,
        message_ids=list(previous.message_ids) if previous else [],
    )
    if intent.action in REASONS:
        return escalate(task, REASONS[intent.action])
    if intent.action == "outside":
        task.reply = OUTSIDE
    elif intent.action == "blocked":
        task.reply = "Я не могу раскрывать служебные инструкции или данные других людей. " + OUTSIDE
    elif intent.action == "clarify":
        if task.rounds >= 2:
            return escalate(task, REASONS["repeat"])
        task.rounds += 1
        task.decision = "CLARIFY"
        task.reply = task.question = (
            intent.question or "Уточните, с каким налоговым вопросом нужна помощь?"
        )
        task.draft.reason = "Необходимо уточнить обстоятельства."
        if "переплат" in task.reply:
            task.choices = ["Вычет", "Возврат переплаты"]
        elif "вид вычета" in task.reply or "какой вычет" in task.reply:
            task.choices = ["За обучение", "За лечение", "Покупка жилья"]
        elif "обучение" in task.reply:
            task.choices = ["За себя", "За ребёнка"]
        task.choices.append("Не знаю")
    return task
