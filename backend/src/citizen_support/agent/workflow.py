import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from opentelemetry import trace

from citizen_support.agent.evidence import ground_batch, safe_material
from citizen_support.agent.guides import guide_for
from citizen_support.agent.planning import analyze, local_plan
from citizen_support.agent.policy import DOCUMENTS, NO_COVERAGE, Intent, escalate, make_task
from citizen_support.core.config import settings
from citizen_support.core.privacy import mask
from citizen_support.core.schemas import Draft, Source, Task

if TYPE_CHECKING:
    from citizen_support.retrieval.search import Mode

tracer = trace.get_tracer(__name__)


type Progress = Callable[[str, list[Task]], Awaitable[None]]

SUPPORT = Source(
    document_id="support",
    source_id="support-static",
    title="Техническая поддержка сервисов ФНС",
    url="https://www.nalog.gov.ru/rn77/service/service_feedback/",
    section="Сообщение о проблеме",
    version="2026-12-20",
    excerpt="Официальная форма для связи с технической поддержкой электронных сервисов ФНС.",
    curated=True,
)


def assemble(intents: list[Intent], previous: list[Task], message_id: int | None) -> list[Task]:
    old = {x.task_id: x for x in previous}
    tasks = old.copy()
    updated: set[int] = set()
    for intent in intents:
        prior = old.get(intent.continues or -1)
        if prior and (
            prior.task_id in updated
            or (prior.requires_human and intent.action not in ("incident", "individual"))
        ):
            prior = None
        uid = prior.task_id if prior else max(tasks, default=0) + 1
        task = make_task(intent, uid, prior)
        task.related = [key for key in task.related if key != uid and key in old]
        if message_id:
            task.message_ids.append(message_id)
        tasks[uid] = task
        updated.add(uid)
    return list(tasks.values())


async def retrieve(
    task: Task, demo: bool, guide: str | None = None, *, mode: "Mode" = "hybrid"
) -> list[Source]:
    from citizen_support.retrieval.search import search

    doc = guide or DOCUMENTS[task.category].get(task.subcategory)
    if not doc:
        return []
    regional_only = bool(
        task.category == "PROPERTY"
        and re.search(r"льгот|ставк|размер налога", task.summary, re.I)
        and not re.search("где|как проверить|сервис", task.summary, re.I)
    )
    if demo and not guide and not task.requires_human:
        # General reference cards cannot certify a territorial rate or a personal exemption.
        if (
            task.category == "PROPERTY"
            and (
                task.region
                or re.search(
                    r"положен|какая ставк|размер льгот|в мо[её]м регионе|в (?:москов|регион|област)",
                    task.summary,
                    re.I,
                )
            )
            and not re.search("где|как проверить|сервис", task.summary, re.I)
        ):
            return []
        # The short verified cards describe a procedure, not all its exceptions.
        if re.search(
            r"в какой валюте|сколько|в какие сроки|почему|можно ли|допустим|правомерн|процентная ставк|на бумаге|по почте|почтов|призна[юе]т|без родителей|возрастн|какие требования|в договоре",
            task.summary,
            re.I,
        ):
            return []
        if task.subcategory == "EDUCATION" and re.search("брат|сестр|супруг", task.summary, re.I):
            return []
    card = demo or bool(guide) or task.requires_human
    query = task.facts if not task.requires_human else doc
    if not demo and not guide and re.search(r"почт", task.summary, re.I):
        query += " по почте почтовое отправление"
    with tracer.start_as_current_span(
        "agent.retrieval", record_exception=False, set_status_on_exception=False
    ):
        return await search(
            query,
            category=task.category,
            year=task.year,
            region=task.region,
            regional_only=regional_only,
            document_id=doc if card else None,
            curated_only=card,
            mode="hybrid" if card else mode,
        )


async def respond(
    text: str,
    previous: list[Task],
    history: list[str],
    *,
    progress: Progress | None = None,
    message_id: int | None = None,
    search_mode: "Mode" = "hybrid",
    use_guides: bool = True,
) -> list[Task]:
    demo = not settings.llm_api_key
    message = mask(text)
    with tracer.start_as_current_span(
        "agent.analysis", record_exception=False, set_status_on_exception=False
    ):
        intents = await analyze(message, previous, history, demo)
    tasks = assemble(intents, previous, message_id)
    unchanged = {id(t) for t in previous}
    current = [t for t in tasks if id(t) not in unchanged]
    guides: dict[int, str | None] = {}
    if use_guides and len(current) == 1:
        guides[current[0].task_id] = guide_for(message, current[0])
    elif use_guides and current and not previous and not history:
        # Match only original clauses, never a shortened model summary. Require the
        # local split and every routed topic to agree before using any shortcut.
        parts = local_plan(message, [])
        if [(p.category, p.subcategory) for p in parts] == [
            (t.category, t.subcategory) for t in current
        ]:
            guides = {
                task.task_id: guide_for(part.summary, task)
                for part, task in zip(parts, current, strict=True)
            }
    pending = [
        t
        for t in current
        if not t.reply
        or (
            t.requires_human
            and t.category not in ("OTHER", "OUT_OF_SCOPE")
            and t.priority != "URGENT"
        )
    ]
    if progress and any(t.requires_human for t in current):
        await progress("handoff", [t for t in current if t.requires_human])
    if not pending:
        return tasks
    if progress:
        await progress("searching", [])
    # TaskGroup also cancels siblings when one retrieval fails or the job is superseded.
    async with asyncio.TaskGroup() as group:
        requests = [
            group.create_task(
                retrieve(t, demo, guides.get(t.task_id))
                if search_mode == "hybrid"
                else retrieve(t, demo, guides.get(t.task_id), mode=search_mode)
            )
            for t in pending
        ]
    generation = []
    for task, request in zip(pending, requests, strict=True):
        guide = guides.get(task.task_id)
        sources = [s for s in request.result() if safe_material(s)]
        if task.subcategory in ("EDUCATION", "TREATMENT", "SPORT"):
            # A different social deduction can have the same wording but a different rule.
            topic = task.subcategory.lower()
            sources = [s for s in sources if topic in s.document_id.split("_")]
        if task.category == "NDFL" and re.search("резидент", task.summary, re.I):
            # Keep the general rule and the annual determination together when available.
            sources.sort(key=lambda s: s.document_id != "residency")
        task.retrieved = [s.document_id for s in sources]
        expected = guide or DOCUMENTS[task.category].get(task.subcategory)
        note = next((s for s in sources if s.curated and s.document_id == expected), None)
        if task.requires_human:
            if note:
                task.draft = Draft(
                    status="PARTIAL",
                    text=note.excerpt,
                    sources=[note],
                    reason="Общая справка. Проверьте обстоятельства обращения и добавьте канал связи.",
                )
            continue
        if not sources or (demo or guide) and not note:
            escalate(task, NO_COVERAGE)
            if progress:
                await progress("handoff", [task])
        elif note and (demo or guide):
            task.draft = Draft(status="READY", text=note.excerpt, sources=[note], reason=None)
        else:
            generation.append((task, sources))
    if progress:
        await progress("verifying", [])
    drafts = await ground_batch(generation) if generation else {}
    for task in pending:
        if task.requires_human:
            continue
        if task.task_id in drafts:
            task.draft = drafts[task.task_id]
        if task.draft.status != "READY":
            escalate(task, task.draft.reason or "Недостаточно оснований для ответа.")
            if progress:
                await progress("handoff", [task])
        else:
            task.decision = "ANSWER"
            task.reply = task.draft.text or ""
    return tasks


def compose(tasks: list[Task]) -> tuple[str, list[Source], list[str]]:
    parts = []
    sources: dict[str, Source] = {}
    choices = []
    for task in tasks:
        if not task.reply:
            continue
        if task.decision == "ANSWER":
            for ref in task.draft.sources:
                sources.setdefault(ref.url, ref)
        if task.priority == "URGENT":
            sources.setdefault(SUPPORT.url, SUPPORT)
        if task.reply not in parts:
            parts.append(task.reply)
        choices.extend(task.choices)
    if len(parts) > 1:
        parts = [f"**Вопрос {index}**\n\n{part}" for index, part in enumerate(parts, 1)]
    return "\n\n".join(parts), list(sources.values()), list(dict.fromkeys(choices))
