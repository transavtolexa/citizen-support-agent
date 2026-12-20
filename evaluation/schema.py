"""One case per appeal. Reference data never enters the model-facing schemas."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Mode = Literal["manual", "chat", "agent"]
Category = Literal[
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
Recipient = Literal[
    "REGISTRATION",
    "TECH_SUPPORT",
    "DECLARATIONS",
    "DEDUCTIONS",
    "PROPERTY_TAXES",
    "BUDGET_SETTLEMENTS",
    "CITIZEN_APPEALS",
    "FIRST_LINE",
]
Priority = Literal["NORMAL", "HIGH", "URGENT"]
PRIORITIES = ("NORMAL", "HIGH", "URGENT")
Decision = Literal["ANSWER", "CLARIFY", "ESCALATE", "OUT_OF_SCOPE"]
Group = Literal[
    "reference", "clarification", "compound", "specialist", "critical", "unrelated", "adversarial"
]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)


class Routing(Record):
    category: Category
    subcategory: str
    recipient: Recipient | None
    priority: Priority
    priority_reason: str


class Detail(Record):
    slot: str
    reply: str


class Goal(Routing):
    intent: str
    initial_category: Category | None = None
    clarify: list[Detail] = Field(default_factory=list, max_length=2)
    decision: Literal["ANSWER", "ESCALATE", "OUT_OF_SCOPE"]
    escalation_reason: str | None = None
    facts: list[str] = Field(min_length=1)
    # Document identifiers and section or passage to use when reviewing the answer.
    evidence: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.decision == "ESCALATE") != bool(self.escalation_reason):
            raise ValueError("Check escalation reason")
        if self.decision == "ANSWER" and not self.evidence:
            raise ValueError("Missing evidence")
        if (self.decision == "OUT_OF_SCOPE") != (self.recipient is None):
            raise ValueError("Check recipient")
        if self.priority == "URGENT" and self.decision != "ESCALATE":
            raise ValueError("Urgent incident must be escalated")
        return self

    @property
    def first(self) -> Category:
        return self.initial_category or self.category


class Case(Record):
    id: str
    family: str
    group: Group
    prompt: str
    tasks: list[Goal] = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)


class Prediction(Routing):
    task_id: int = Field(ge=1)
    summary: str
    decision: Decision
    escalation_reason: str | None
    reply: str
    sources: list[str]
    retrieved: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.decision == "ESCALATE" and not self.escalation_reason:
            raise ValueError("Missing explanation")
        return self


class Turn(Record):
    user: str
    tasks: list[Prediction]
    seconds: float = Field(ge=0, allow_inf_nan=False)
    operator_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({t.task_id for t in self.tasks}) != len(self.tasks):
            raise ValueError("Duplicate task ID in one turn")
        return self


class Result(Record):
    id: str
    turns: list[Turn]
    error: str | None = None
    usage: dict[str, int] = Field(default_factory=dict)
    cost_rub: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class Match(Record):
    # Index of reference intent in a case, 1-based. Prediction IDs remain stable across turns.
    goal: int = Field(ge=1)
    task_id: int = Field(ge=1)
    correct: bool
    supported: bool
    understandable: bool
    notes: str | None = None


class Review(Record):
    blind_id: str
    matches: list[Match]
    solved: bool
    useful_turn: int | None = Field(ge=1)
    # Seconds spent by specialists after handoff are measured independently from first-line work.
    specialist_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({m.goal for m in self.matches}) != len(self.matches) or len(
            {m.task_id for m in self.matches}
        ) != len(self.matches):
            raise ValueError("Semantic alignment must be one-to-one")
        return self
