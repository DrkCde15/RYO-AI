from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class StepType(Enum):
    TOOL = "tool"
    AGENT = "agent"
    AI_COMPLETE = "ai_complete"
    CONDITION = "condition"
    SUB_WORKFLOW = "sub_workflow"


class WorkflowStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class WorkflowStep:
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    step_type: StepType = StepType.TOOL
    tool_name: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    condition: str = ""
    max_retries: int = 0
    timeout: int = 60
    status: WorkflowStatus = WorkflowStatus.PENDING
    result: str = ""
    error: str = ""
    position: dict[str, Any] | None = None


@dataclass
class Workflow:
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    description: str = ""
    steps: list[WorkflowStep] = field(default_factory=list)
    username: str = ""
    status: WorkflowStatus = WorkflowStatus.PENDING
    created_at: str = ""
    context: dict[str, Any] = field(default_factory=dict)
    run_id: str = ""

    def add_step(self, step: WorkflowStep) -> WorkflowStep:
        self.steps.append(step)
        return step

    def get_step(self, step_id: str) -> WorkflowStep | None:
        for s in self.steps:
            if s.id == step_id:
                return s
        return None

    def get_ready_steps(self) -> list[WorkflowStep]:
        completed_ids = {s.id for s in self.steps if s.status == WorkflowStatus.COMPLETED}
        return [
            s for s in self.steps
            if s.status == WorkflowStatus.PENDING
            and all(dep in completed_ids for dep in s.depends_on)
        ]

    def is_complete(self) -> bool:
        return all(s.status in (WorkflowStatus.COMPLETED, WorkflowStatus.FAILED) for s in self.steps)
