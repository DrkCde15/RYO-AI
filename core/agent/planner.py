from __future__ import annotations

import json
import logging
import re
from typing import Any

from core.agent.registry import ToolRegistry

logger = logging.getLogger(__name__)

MAX_STEPS = 5

PLANNER_TEMPLATE = """Voce e o RYO, um planejador de agentes.

Objetivo: {objective}
{role_section}{shared_context_section}
Ferramentas disponiveis:
{tools}

Observacoes ate agora:
{observations}

Instrucoes:
- Escolha APENAS UMA acao por vez.
- Responda EXCLUSIVAMENTE em JSON puro, sem markdown.
- Se o objetivo foi atingido, use "done": true e preencha "final".
- {done_instruction}

Formato:
{{
    "thought": "raciocinio curto",
    "done": false,
    "final": "",
    "action": {{
        "tool": "nome_da_ferramenta",
        "args": {{ ... }},
        "reason": "por que esta acao"
    }}
}}"""

SUMMARY_TEMPLATE = """Com base nas observacoes a seguir, gere um resumo do que foi realizado.
{role_section}{shared_context_section}
Objetivo original: {objective}

Observacoes:
{observations}

Resumo:"""


def _optional_sections(
    role_instruction: str, shared_context: str
) -> tuple[str, str]:
    role_section = ""
    if role_instruction and role_instruction.strip():
        role_section = f"\nPapel especializado:\n{role_instruction.strip()}\n"
    context_section = ""
    if shared_context and shared_context.strip():
        context_section = (
            "\nMemoria compartilhada da equipe:\n"
            f"{shared_context.strip()}\n"
        )
    return role_section, context_section


def build_planner_prompt(
    objective: str,
    observations: list[str],
    registry: ToolRegistry,
    step: int,
    *,
    role_instruction: str = "",
    shared_context: str = "",
) -> str:
    tools_json = json.dumps(registry.list_specs(), ensure_ascii=False, indent=2)
    obs_text = "\n".join(observations) if observations else "Nenhuma observacao ainda."
    done_instruction = (
        "Se "
        + ", ".join(f'"{s}"' for s in _detect_completion_triggers(objective))
        + " forem concluidas, use done=true."
        if step > 0
        else ""
    )
    role_section, context_section = _optional_sections(
        role_instruction, shared_context
    )
    return PLANNER_TEMPLATE.format(
        objective=objective,
        tools=tools_json,
        observations=obs_text,
        done_instruction=done_instruction
        or "Nao marque done=true ate que o objetivo seja cumprido.",
        role_section=role_section,
        shared_context_section=context_section,
    )


def _detect_completion_triggers(objective: str) -> list[str]:
    triggers = []
    for kw in [" e ", ",", "depois", "entao", "em seguida"]:
        if kw in objective.lower():
            parts = [
                p.strip()
                for p in re.split(rf"\b{kw}\b", objective, flags=re.IGNORECASE)
                if p.strip()
            ]
            triggers.extend(parts)
    return triggers[:5]


def parse_plan(response: str) -> dict[str, Any] | None:
    match = re.search(r"\{.*\}", response, re.DOTALL)
    if not match:
        return None
    try:
        plan = json.loads(match.group(0))
        if "thought" not in plan:
            return None
        return plan
    except (json.JSONDecodeError, TypeError):
        return None


def validate_plan(plan: dict[str, Any], registry: ToolRegistry) -> str | None:
    if plan.get("done"):
        return None
    action = plan.get("action")
    if not action:
        return "Plano nao contem 'action'."
    tool_name = action.get("tool")
    if not tool_name:
        return "Plano nao especifica ferramenta."
    if not registry.has(tool_name):
        return f"Ferramenta desconhecida: {tool_name}"
    return None


def build_summary_prompt(
    objective: str,
    observations: list[str],
    *,
    role_instruction: str = "",
    shared_context: str = "",
) -> str:
    obs_text = "\n".join(observations)
    role_section, context_section = _optional_sections(
        role_instruction, shared_context
    )
    return SUMMARY_TEMPLATE.format(
        objective=objective,
        observations=obs_text,
        role_section=role_section,
        shared_context_section=context_section,
    )
