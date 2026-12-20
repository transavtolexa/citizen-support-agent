"""Shared internal data contracts. The public API explicitly projects citizen-safe fields."""

from typing import Literal, Self, get_args
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator

type Priority = Literal["NORMAL", "HIGH", "URGENT"]
type Category = Literal[
    "INN",
    "ACCOUNT",
    "NDFL",
    "TAX_DEDUCTION",
    "PROPERTY",
    "PAYMENTS_AND_REFUNDS",
    "APPEALS",
    "OTHER",
    "OUT_OF_SCOPE",
]
type Recipient = Literal[
    "REGISTRATION",
    "TECH_SUPPORT",
    "DECLARATIONS",
    "DEDUCTIONS",
    "PROPERTY_TAXES",
    "BUDGET_SETTLEMENTS",
    "CITIZEN_APPEALS",
    "FIRST_LINE",
]
type Decision = Literal["ANSWER", "CLARIFY", "ESCALATE", "OUT_OF_SCOPE"]
PRIORITIES = get_args(Priority.__value__)
ROUTES: dict[Category, Recipient | None] = {
    "INN": "REGISTRATION",
    "ACCOUNT": "TECH_SUPPORT",
    "NDFL": "DECLARATIONS",
    "TAX_DEDUCTION": "DEDUCTIONS",
    "PROPERTY": "PROPERTY_TAXES",
    "PAYMENTS_AND_REFUNDS": "BUDGET_SETTLEMENTS",
    "APPEALS": "CITIZEN_APPEALS",
    "OTHER": "FIRST_LINE",
    "OUT_OF_SCOPE": None,
}


class Citation(BaseModel):
    source_id: str
    title: str
    url: str
    section: str
    version: str

    @field_validator("url")
    @classmethod
    def official(cls, value: str) -> str:
        url = urlsplit(value)
        if url.scheme != "https" or url.netloc not in {
            "www.nalog.gov.ru",
            "nalog.gov.ru",
            "service.nalog.ru",
            "lkfl2.nalog.ru",
            "data.nalog.ru",
            "lkfl.nalog.ru",
            "order.nalog.ru",
        }:
            raise ValueError("unapproved source")
        return value


class Source(Citation):
    document_id: str
    excerpt: str
    curated: bool = False


class Draft(BaseModel):
    status: Literal["UNAVAILABLE", "PARTIAL", "READY"] = "UNAVAILABLE"
    text: str | None = None
    reason: str | None = "Оснований для ответа пока нет."
    sources: list[Source] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.status == "UNAVAILABLE":
            if self.text is not None or self.sources or not self.reason:
                raise ValueError("unavailable draft must only contain a reason")
        elif not self.sources or not self.text or (self.status == "READY") != (self.reason is None):
            raise ValueError("draft lacks evidence or has inconsistent status")
        return self


class Task(BaseModel):
    task_id: int
    summary: str
    category: Category
    subcategory: str
    recipient: Recipient | None
    priority: Priority
    priority_reason: str
    decision: Decision
    requires_human: bool
    escalation_reason: str | None = None
    draft: Draft = Field(default_factory=Draft)
    question: str | None = None
    choices: list[str] = Field(default_factory=list)
    reply: str = ""
    retrieved: list[str] = Field(default_factory=list)
    rounds: int = 0
    facts: str = ""
    year: int | None = None
    region: str | None = None
    message_ids: list[int] = Field(default_factory=list)
    related: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.decision == "ESCALATE") != self.requires_human or bool(
            self.escalation_reason
        ) != self.requires_human:
            raise ValueError("inconsistent handoff")
        if self.decision == "ANSWER" and self.draft.status != "READY":
            raise ValueError("answer must be ready")
        if self.decision == "CLARIFY" and (not self.question or not 1 <= self.rounds <= 2):
            raise ValueError("invalid clarification")
        if self.recipient != ROUTES[self.category]:
            raise ValueError("invalid route")
        return self
