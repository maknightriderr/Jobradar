from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import ClassVar, Generic, TypeVar

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.models import AgentExecutionLog, AgentTask
from app.services.llm import LLMClient, get_llm

log = logging.getLogger("agents")

I = TypeVar("I", bound=BaseModel)
O = TypeVar("O", bound=BaseModel)


class NonRetryableError(Exception):
    """The task cannot succeed by retrying (bad input, missing prerequisite)."""


@dataclass
class AgentContext:
    db: Session
    task: AgentTask

    @property
    def llm(self) -> LLMClient:
        return get_llm()

    def log(self, message: str, level: str = "info", **data) -> None:
        getattr(log, level if level in ("debug", "info", "warning", "error") else "info")(
            "[%s#%s] %s", self.task.agent_key, self.task.id, message)
        self.db.add(AgentExecutionLog(task_id=self.task.id, level=level, message=message[:2000], data=data))


class Agent(Generic[I, O]):
    key: ClassVar[str]
    no: ClassVar[int]
    name: ClassVar[str]
    purpose: ClassVar[str]
    Input: ClassVar[type[BaseModel]]
    Output: ClassVar[type[BaseModel]]
    max_attempts: ClassVar[int] = 3
    retry_backoff_sec: ClassVar[int] = 30
    timeout_sec: ClassVar[int] = 600

    def run(self, ctx: AgentContext, inp: I) -> O:  # pragma: no cover - abstract
        raise NotImplementedError


REGISTRY: dict[str, Agent] = {}


def register(cls: type[Agent]) -> type[Agent]:
    REGISTRY[cls.key] = cls()
    return cls
