from __future__ import annotations

import logging
from typing import Any

from core.agent.agent import Agent, AgentState
from core.agent.registry import ToolRegistry
from core.agent.tool import ToolContext
from core.events import Event, Events
from core.module import Module

logger = logging.getLogger(__name__)


class AgentOrchestratorModule(Module):
    def __init__(self, container) -> None:
        super().__init__(container)
        self._registry: ToolRegistry | None = None

    @property
    def registry(self) -> ToolRegistry:
        assert self._registry is not None
        return self._registry

    def init(self) -> None:
        self._registry = ToolRegistry()
        self.container.register("tool_registry", self._registry)
        self.container.register("agent_orchestrator", self)
        self.container.event_bus.subscribe(Events.AGENT_RAN, self._on_agent_event)
        logger.info("Agent Orchestrator initialized")

    def start(self) -> None:
        logger.info("Tool registry has %d tools", len(self._registry))

    def _on_agent_event(self, event: Event) -> None:
        pass

    def _get_ai_complete(self):
        try:
            gw = self.container.resolve("aigatewaymodule")
            return gw.complete
        except Exception:
            from ai_service import gerar_resposta_ia
            return lambda prompt, username=None: gerar_resposta_ia(prompt, username=username or "")

    def _ensure_tools_registered(self) -> bool:
        """Registra as ferramentas legadas na primeira execucao do agente.

        O registro e lazy porque ``tools.py`` depende de bibliotecas de
        desktop/Windows que nao devem ser exigidas apenas para iniciar o core.
        Retorna False se nenhuma ferramenta pôde ser carregada.
        """
        if len(self._registry) > 0:
            return True
        try:
            from core.agent.legacy_adapter import register_legacy_tools

            total = register_legacy_tools(self._registry)
            logger.info("Registered %d legacy tools in the core registry", total)
        except Exception as exc:
            logger.warning("Could not register legacy tools: %s", exc)
        return len(self._registry) > 0

    def run_agent(self, objective: str, username: str, token: str | None = None,
                  session_id: str | None = None, status: Any = None,
                  confirm_callback: Any = None) -> str:
        if not self._ensure_tools_registered():
            raise RuntimeError(
                "Nenhuma ferramenta disponível para o agente; "
                "verifique a instalacao das dependencias de ferramentas."
            )
        agent = Agent(
            self.registry,
            self._get_ai_complete(),
            confirm_callback=confirm_callback,
        )
        ctx = ToolContext(
            username=username,
            token=token,
            session_id=session_id,
            extra={"status": status},
        )
        result = agent.run(objective, ctx)

        self.container.event_bus.publish(Event(
            name=Events.AGENT_RAN,
            data={
                "task_id": agent.task_id,
                "objective": objective,
                "username": username,
                "state": agent.state.value,
                "steps": agent.steps,
            },
        ))

        status_data = agent.get_status()
        self._persist_task(status_data, username, objective)

        return result

    def _persist_task(self, status: dict[str, Any], username: str, objective: str) -> None:
        try:
            repo = self.container.resolve("agent_task_repository")
        except Exception:
            return

        task_id = status["task_id"]
        state = status["state"]
        result = status.get("result", "")
        error = status.get("error", "")
        db_status = "completed" if state == "completed" else ("failed" if state in ("failed", "cancelled") else "running")

        repo.create(task_id, username, objective, db_status)
        repo.update_status(task_id, db_status, result or error)
