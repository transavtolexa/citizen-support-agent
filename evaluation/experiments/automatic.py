"""Run one case without writing appeals to the citizen or operator registries."""

import asyncio
from dataclasses import asdict
from time import perf_counter
from typing import Literal

from citizen_support.agent.workflow import SUPPORT, respond
from citizen_support.core.schemas import Task
from citizen_support.integrations import cloud
from evaluation.baselines import chat
from evaluation.experiments.dialogue import clean, next_reply
from evaluation.schema import Answer, Case, Prediction, Result, Turn

type System = Literal["agent", "chat"]
type Variant = Literal["full", "lexical", "no_guides"]
type Tariffs = tuple[float, float, float]


def original(task: Task) -> Prediction:
    # Private drafts and sources for escalations must not be graded as public answers.
    sources = [s.url for s in task.draft.sources] if task.decision == "ANSWER" else []
    if task.priority == "URGENT":
        sources.append(SUPPORT.url)
    return clean(
        Answer(
            task_id=task.task_id,
            summary=task.summary,
            category=task.category,
            subcategory=task.subcategory,
            recipient=task.recipient,
            priority=task.priority,
            priority_reason=task.priority_reason,
            decision=task.decision,
            escalation_reason=task.escalation_reason,
            reply=task.reply,
            sources=list(dict.fromkeys(sources)),
        ),
        task.retrieved,
    )


def cost(usage: cloud.Usage, prices: Tariffs | None) -> float | None:
    units = (usage.input_tokens, usage.output_tokens, usage.embedding_tokens)
    if prices is None or usage.llm_calls + usage.embedding_calls != usage.metered_calls:
        return None
    return sum(price * quantity for price, quantity in zip(prices, units, strict=True)) / 1_000_000


async def run_case(
    case: Case,
    mode: System,
    step_limit: float,
    prices: Tariffs | None,
    *,
    variant: Variant = "full",
) -> Result:
    turns: list[Turn] = []
    history: list[str] = []
    prior: list[Task] = []
    error = None
    transfers: dict[int, Prediction] = {}

    async def record_handoff(event: str, items: list[Task]) -> None:
        if event == "handoff":
            transfers.update({item.task_id: original(item) for item in items})

    with cloud.measure_usage() as usage:
        while message := next_reply(case, turns):
            transfers.clear()
            started = perf_counter()
            try:
                async with asyncio.timeout(step_limit):
                    if mode == "chat":
                        tasks = [clean(t) for t in await chat.complete(message, turns)]
                    elif variant == "full":
                        prior = await respond(message, prior, history, progress=record_handoff)
                        tasks = [original(t) for t in prior]
                    else:
                        prior = await respond(
                            message,
                            prior,
                            history,
                            progress=record_handoff,
                            search_mode="lexical" if variant == "lexical" else "hybrid",
                            use_guides=variant != "no_guides",
                        )
                        tasks = [original(t) for t in prior]
                    if not tasks:
                        raise ValueError("No answer")
                    turns.append(Turn(user=message, tasks=tasks, seconds=perf_counter() - started))
                    history.extend(
                        ["Гражданин: " + message, "Помощник: " + "\n".join(t.reply for t in tasks)]
                    )
            except Exception as exc:
                # A failed case remains in the sample. Never persist provider exceptions verbatim.
                if transfers:
                    # An earlier handoff remains valid even when another task times out.
                    turns.append(
                        Turn(
                            user=message,
                            tasks=list(transfers.values()),
                            seconds=perf_counter() - started,
                        )
                    )
                error = type(exc).__name__
                break
    return Result(
        id=case.id, turns=turns, error=error, usage=asdict(usage), cost_rub=cost(usage, prices)
    )
