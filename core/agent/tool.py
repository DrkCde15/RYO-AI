from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolContext:
    username: str
    token: str | None = None
    session_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolResult:
    observation: str
    status: str = "success"
    data: dict[str, Any] | None = None


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, str]
    requires_confirmation: bool = False


class BaseTool(ABC):
    spec: ToolSpec

    @abstractmethod
    def execute(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        ...

    @property
    def name(self) -> str:
        return self.spec.name

    def prompt_description(self) -> dict[str, Any]:
        return {
            "name": self.spec.name,
            "description": self.spec.description,
            "parameters": self.spec.parameters,
            "requires_confirmation": self.spec.requires_confirmation,
        }
