from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection

from citizen_support.agent.planning import local_plan
from citizen_support.agent.policy import (
    GREETING,
    REASONS,
    escalate,
    has_incident,
    requests_operator,
)
from citizen_support.agent.workflow import assemble
from citizen_support.conversations.store import (
    append_message,
    event,
    handoff,
    invalidate,
    lock_chat,
    preserve_pending,
    tasks_for,
)
from citizen_support.core.config import settings
from citizen_support.core.logging import job_parent
from citizen_support.core.privacy import REDACTED, mask
from citizen_support.database.queries import run, scalar


async def enqueue(db: AsyncConnection, cid: int, mid: int, urgent: bool = False) -> bool:
    # Serialize the short admission check across API replicas. No worker holds this lock.
    await run(db, "SELECT pg_advisory_xact_lock(42151)")
    if await scalar(db, "SELECT count(*) FROM jobs") >= settings.max_pending:
        if urgent:
            return False
        raise HTTPException(
            429, "Очередь заполнена. Повторите отправку позже или позовите оператора."
        )
    await run(
        db,
        """WITH started AS (
        UPDATE conversations SET generation=generation+1,stage='analyzing' WHERE id=:cid
        RETURNING id,generation)
        INSERT INTO jobs(conversation_id,generation,message_id,trace_id)
        SELECT id,generation,:mid,:trace FROM started""",
        cid=cid,
        mid=mid,
        trace=job_parent(),
    )
    await run(
        db,
        """UPDATE appeals SET status='PROCESSING' WHERE id=
        (SELECT appeal_id FROM conversations WHERE id=:cid) AND status<>'WAITING_FOR_OPERATOR'""",
        cid=cid,
    )
    await event(db, cid, "agent.analyzing")
    return True


async def _new_appeal(db: AsyncConnection, cid: int, body: str) -> int:
    aid = int(
        await scalar(
            db,
            """INSERT INTO appeals(conversation_id,summary,status)
        VALUES(:cid,:summary,'RECEIVED') RETURNING id""",
            cid=cid,
            summary=body[:240],
        )
    )
    await run(db, "UPDATE conversations SET appeal_id=:aid WHERE id=:cid", aid=aid, cid=cid)
    return aid


async def receive(
    db: AsyncConnection, cid: int, owner: str, raw: str, *, button: bool = False
) -> None:
    body = mask(raw)
    if not body:
        raise HTTPException(422, "Введите текст сообщения.")
    chat = await lock_chat(db, cid, owner)
    if chat.status == "closed":
        raise HTTPException(409, "Диалог завершён.")
    if button and chat.status in ("waiting", "active"):
        return
    if chat.human_only:
        await append_message(db, cid, "citizen", body)
        if REDACTED in body:
            await append_message(db, cid, "system", "Чувствительные сведения скрыты.")
        await event(db, cid, "message.accepted")
        return
    direct = button or requests_operator(body)
    risk = has_incident(body)
    if chat.stage:
        if not (direct or risk or chat.stage == "failed"):
            raise HTTPException(409, "Дождитесь ответа или остановите подготовку.")
        if direct or risk:
            await preserve_pending(db, cid)
        await invalidate(db, cid)
    if chat.last_message is None:
        await run(
            db, "UPDATE conversations SET title=:title WHERE id=:cid", title=body[:55], cid=cid
        )
    if GREETING.fullmatch(body) and not direct:
        await append_message(db, cid, "citizen", body)
        await append_message(db, cid, "agent", "Здравствуйте! Чем помочь по вопросам ФНС?")
        await event(db, cid, "message.completed")
        return
    aid = chat.appeal_id if chat.appeal_status != "CANCELLED" else None
    previous = await tasks_for(db, aid) if aid else []
    plan = local_plan(body, previous)
    # Opening a new appeal and updating a task must use the same context decision.
    # While an operator is pending, even independent tasks stay in the shared card.
    if not aid or (
        chat.appeal_status == "RESOLVED_BY_AGENT"
        and not direct
        and not any(intent.continues for intent in plan)
    ):
        aid = await _new_appeal(db, cid, body)
        previous = []
    mid = await append_message(db, cid, "citizen", body)
    if REDACTED in body:
        await append_message(
            db, cid, "system", "В сообщении обнаружены и скрыты чувствительные сведения."
        )
    await event(db, cid, "message.accepted")
    initial = assemble(plan, previous, mid)
    required = [t for t in initial if mid in t.message_ids and t.requires_human]
    if direct and not risk:
        targets = [t for t in initial if t.subcategory != "OPERATOR"]
        if targets:
            required = []
            for original in targets:
                task = original.model_copy(deep=True)
                if not task.requires_human:
                    escalate(task, REASONS["operator"])
                if mid not in task.message_ids:
                    task.message_ids.append(mid)
                required.append(task)
    if required:
        await handoff(db, cid, aid, required, mid)
    if direct or (risk and len(plan) == 1):
        return
    if not await enqueue(db, cid, mid, bool(required) or chat.status == "waiting"):
        supplemental = [t for t in initial if mid in t.message_ids and not t.requires_human]
        for task in supplemental:
            if not task.reply:
                escalate(task, "Автоматическая обработка занята. Требуется ответ оператора.")
        await handoff(db, cid, aid, supplemental, mid)
        await append_message(
            db, cid, "system", "Автоматическая обработка занята. Специалист увидит все вопросы."
        )
        await event(db, cid, "message.failed")


async def control(db: AsyncConnection, cid: int, owner: str, action: str) -> None:
    chat = await lock_chat(db, cid, owner)
    if chat.status == "closed":
        return
    if action == "retry":
        if chat.stage != "failed" or chat.status == "active":
            raise HTTPException(409, "Нет сообщения для повтора.")
        mid = await scalar(
            db,
            "SELECT max(id) FROM messages WHERE conversation_id=:cid AND role='citizen'",
            cid=cid,
        )
        await enqueue(db, cid, mid)
        return
    if action == "cancel":
        if not chat.stage:
            return
        if chat.status == "waiting":
            await preserve_pending(db, cid)
        await invalidate(db, cid)
        if chat.status != "waiting":
            await run(
                db,
                "UPDATE appeals SET status=:status WHERE id=:aid",
                aid=chat.appeal_id,
                status="AWAITING_CLARIFICATION" if chat.status == "question" else "CANCELLED",
            )
        await append_message(db, cid, "system", "Подготовка ответа остановлена.")
        await event(db, cid, "message.cancelled")
        return
    await invalidate(db, cid)
    await run(db, "UPDATE conversations SET status='closed' WHERE id=:cid", cid=cid)
    await run(
        db,
        """UPDATE appeals SET status='CANCELLED' WHERE id=:aid
        AND status NOT IN ('RESOLVED_BY_AGENT','RESOLVED_BY_OPERATOR')""",
        aid=chat.appeal_id,
    )
    await append_message(db, cid, "system", "Диалог завершён.")
    await event(db, cid, "conversation.closed")
