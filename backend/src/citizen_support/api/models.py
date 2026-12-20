from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from citizen_support.core.schemas import Category, Citation, Decision, Draft, Priority, Recipient

type Status = Literal[
    "RECEIVED",
    "PROCESSING",
    "AWAITING_CLARIFICATION",
    "RESOLVED_BY_AGENT",
    "WAITING_FOR_OPERATOR",
    "IN_PROGRESS",
    "RESOLVED_BY_OPERATOR",
    "CANCELLED",
]


class Session(BaseModel):
    operator: str | None
    demo: bool
    simulation_only: bool
    knowledge: dict[str, str]


class Conversation(BaseModel):
    id: int
    title: str
    status: Literal["chat", "question", "waiting", "active", "closed"]
    stage: Literal["analyzing", "searching", "verifying", "failed"] | None
    unread: bool
    updated_at: datetime
    appeal_id: int | None
    operator: str | None


class Page[T](BaseModel):
    items: list[T]
    total: int


class Message(BaseModel):
    id: int
    role: Literal["citizen", "agent", "operator", "system"]
    text: str
    created_at: datetime
    author: str | None
    sources: list[Citation]
    choices: list[str]
    helpful: bool | None


class History(BaseModel):
    conversation: Conversation
    items: list[Message]
    has_more: bool


class Original(BaseModel):
    category: Category
    subcategory: str
    recipient: Recipient | None
    priority: Priority
    priority_reason: str
    draft: Draft
    decision: Decision
    requires_human: bool
    escalation_reason: str | None


class TaskView(Original):
    task_id: int
    summary: str
    question: str | None
    original: Original | None
    working_draft: str | None


class Appeal(BaseModel):
    appeal_id: int
    conversation_id: int
    summary: str
    priority: Priority
    priority_reason: str
    status: Status
    requires_human: bool
    created_at: datetime
    queued_at: datetime | None
    operator: str | None
    mine: bool
    tasks: list[TaskView]


class Details(Appeal):
    has_operator_reply: bool
    messages: list[Message]
    has_more: bool


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Submission(Input):
    text: str = Field(min_length=1, max_length=2000)


class Reply(Input):
    text: str = Field(min_length=1, max_length=4000)
    source_ids: list[str] = Field(default_factory=list, max_length=30)


class Feedback(Input):
    helpful: bool
    reason: str = Field(default="", max_length=500)


class Read(Input):
    message_id: int


class Edit(Input):
    category: Category | None = None
    subcategory: str | None = Field(default=None, min_length=1, max_length=80)
    priority: Priority | None = None
    recipient: Recipient | None = None
    working_draft: str | None = Field(default=None, max_length=4000)


class Login(Input):
    name: str = Field(min_length=2, max_length=40, pattern=r"^[a-zA-Zа-яА-ЯёЁ -]+$")
    password: str = Field(min_length=1, max_length=128)


class Ok(BaseModel):
    ok: bool = True
