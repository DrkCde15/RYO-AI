from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass
class IntegrationConfig:
    service: str
    token: str
    url: str = ""
    username: str = ""


class BaseIntegration(ABC):
    def __init__(self, config: IntegrationConfig) -> None:
        self.config = config

    @abstractmethod
    def health_check(self) -> bool:
        ...

    @abstractmethod
    def name(self) -> str:
        ...
