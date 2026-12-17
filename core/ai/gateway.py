from __future__ import annotations

import json
import logging
import re
from typing import Any

from core.ai.provider import AIResponse, BaseProvider, ChatMessage
from core.ai.registry import ProviderRegistry
from core.events import Event, Events
from core.module import Module

logger = logging.getLogger(__name__)

AREA_POR_ROLE = {
    "admin": "Administração",
    "tech": "Tecnologia",
    "security": "Segurança",
    "marketing": "Marketing",
    "finance": "Financeiro",
    "legal": "Jurídico",
    "rh": "Recursos Humanos",
    "user": "Geral",
}


def _build_system_prompt(username: str | None = None) -> str:
    contexto = ""
    if username:
        try:
            from modules.permissions.rbac import get_user_roles

            roles = get_user_roles(username)
            if roles:
                nomes = [r["name"] for r in roles]
                areas = list({AREA_POR_ROLE.get(r["name"], r["name"]) for r in roles})
                area_principal = areas[0] if len(areas) == 1 else " / ".join(areas)
                contexto = (
                    f"\nContexto do usuario:\n"
                    f"- Nome: {username}\n"
                    f"- Area: {area_principal}\n"
                    f"- Papeis: {', '.join(nomes)}\n"
                )
        except Exception:
            pass

    return (
        "Voce e o RYO, um assistente tecnico em portugues do Brasil.\n"
        "Seja pratico, claro e objetivo.\n"
        "Quando estiver operando como agente, planeje passos pequenos, use apenas ferramentas permitidas "
        "e solicite confirmacao antes de qualquer acao sensivel, destrutiva ou com impacto externo.\n"
        "Nao invente resultados de ferramentas: use as observacoes recebidas.\n"
        "Para pedidos de programacao, inclua exemplos de codigo quando ajudar.\n"
        f"{contexto}"
    )


class AIGatewayModule(Module):
    def __init__(self, container) -> None:
        super().__init__(container)
        self._registry: ProviderRegistry | None = None

    @property
    def registry(self) -> ProviderRegistry:
        assert self._registry is not None
        return self._registry

    def init(self) -> None:
        self._registry = ProviderRegistry(self.container.settings)
        self.container.register("provider_registry", self._registry)
        self.container.event_bus.subscribe(Events.AI_REQUEST, self._on_ai_event)
        logger.info("AI Gateway initialized with providers: %s", self._registry.list_providers())

    def start(self) -> None:
        provider = self._registry.create_from_env()
        if provider:
            logger.info("Default AI provider: %s / %s", provider.config.name, provider.model_name)
        else:
            logger.warning("No default AI provider configured")

    def _on_ai_event(self, event: Event) -> None:
        pass

    def chat(self, messages: list[ChatMessage], username: str | None = None,
             system_prompt: str | None = None,
             temperature: float = 0.4) -> AIResponse:
        provider = self._registry.resolve(username)
        if not provider:
            raise RuntimeError("No AI provider available")

        sp = system_prompt or _build_system_prompt(username)
        result = provider.chat(messages, system_prompt=sp, temperature=temperature)

        self.container.event_bus.publish(Event(
            name=Events.AI_RESPONSE,
            data={"provider": result.provider, "model": result.model, "length": len(result.content)},
        ))
        return result

    def stream_chat(self, messages: list[ChatMessage], username: str | None = None,
                    system_prompt: str | None = None,
                    temperature: float = 0.4):
        """Gera a resposta em chunks, publicando AI_RESPONSE ao final."""
        provider = self._registry.resolve(username)
        if not provider:
            raise RuntimeError("No AI provider available")

        sp = system_prompt or _build_system_prompt(username)
        collected: list[str] = []
        for chunk in provider.stream_chat(messages, system_prompt=sp, temperature=temperature):
            collected.append(chunk)
            yield chunk

        self.container.event_bus.publish(Event(
            name=Events.AI_RESPONSE,
            data={
                "provider": provider.config.name,
                "model": provider.model_name,
                "length": len("".join(collected)),
            },
        ))

    def complete(self, prompt: str, username: str | None = None,
                 system_prompt: str | None = None,
                 temperature: float = 0.4) -> str:
        return self.chat(
            messages=[ChatMessage(role="user", content=prompt)],
            username=username,
            system_prompt=system_prompt,
            temperature=temperature,
        ).content

    def extract_json(self, message: str, fields: list[str],
                     username: str | None = None) -> dict[str, Any]:
        campos_str = ", ".join(f'"{f}"' for f in fields)
        prompt = (
            f"Extraia informacoes da mensagem do usuario e retorne apenas JSON valido "
            f"com as chaves {campos_str}. Use null para campos nao encontrados.\n\n"
            f"Mensagem: {message}"
        )
        try:
            content = self.complete(
                prompt,
                username=username,
                system_prompt="Voce e um extrator de dados. Retorne apenas JSON valido, sem markdown.",
                temperature=0.0,
            )
            clean = re.search(r"\{.*\}", content, re.DOTALL)
            if clean:
                return json.loads(clean.group(0))
        except Exception as e:
            logger.debug("extract_json failed: %s", e)
        return {}

    def get_status(self, username: str | None = None) -> dict[str, Any]:
        provider = self._registry.resolve(username)
        if not provider:
            return {"disponivel": False}
        return {
            "disponivel": True,
            "modelo": provider.model_name,
            "provedor": provider.config.name,
        }
