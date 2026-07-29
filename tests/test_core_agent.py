"""Integration tests for Phase 4 — Agent Orchestrator."""

import os
import tempfile

import pytest

from core.agent.executor import Executor, format_observation
from core.agent.planner import (
    MAX_STEPS,
    build_planner_prompt,
    build_summary_prompt,
    parse_plan,
    validate_plan,
)
from core.agent.registry import ToolRegistry
from core.agent.tool import BaseTool, ToolContext, ToolResult, ToolSpec


@pytest.fixture(autouse=True)
def _setup():
    db_path = os.path.join(tempfile.gettempdir(), "ryo_test_agent.sqlite3")
    os.environ["SQLITE_DB_PATH"] = db_path
    os.environ["AI_PROVIDER"] = "groq"
    os.environ["API_GROQ"] = "test-key-123"
    yield
    if os.path.exists(db_path):
        os.remove(db_path)


class EchoTool(BaseTool):
    spec = ToolSpec(
        name="echo",
        description="Echo input",
        parameters={"msg": "Message to echo"},
    )

    def execute(self, args, ctx):
        return ToolResult(observation=args.get("msg", "hello"), status="success")


class FailTool(BaseTool):
    spec = ToolSpec(
        name="fail",
        description="Always fails",
        parameters={},
    )

    def execute(self, args, ctx):
        raise RuntimeError("intentional failure")


class ConfirmTool(BaseTool):
    spec = ToolSpec(
        name="confirm_me",
        description="Needs confirmation",
        parameters={},
        requires_confirmation=True,
    )

    def execute(self, args, ctx):
        return ToolResult(observation="confirmed", status="success")


@pytest.fixture
def registry():
    r = ToolRegistry()
    r.register(EchoTool())
    r.register(FailTool())
    r.register(ConfirmTool())
    return r


class TestToolRegistry:
    def test_register_and_resolve(self, registry):
        assert registry.has("echo")
        assert registry.list_tools() == ["confirm_me", "echo", "fail"]

    def test_execute_success(self, registry):
        ctx = ToolContext(username="test")
        result = registry.execute("echo", {"msg": "hi"}, ctx)
        assert result.observation == "hi"
        assert result.status == "success"

    def test_execute_unknown(self, registry):
        ctx = ToolContext(username="test")
        with pytest.raises(LookupError):
            registry.execute("nonexistent", {}, ctx)

    def test_list_specs(self, registry):
        specs = registry.list_specs()
        names = {s["name"] for s in specs}
        assert "echo" in names
        assert "fail" in names
        assert "confirm_me" in names


class TestPlanner:
    def test_build_prompt_includes_tools(self, registry):
        prompt = build_planner_prompt("Test objective", [], registry, 1)
        assert "Test objective" in prompt
        assert "echo" in prompt

    def test_build_prompt_with_observations(self, registry):
        prompt = build_planner_prompt("Test", ["1. echo [success]: done"], registry, 1)
        assert "echo [success]" in prompt

    def test_parse_valid_plan(self):
        plan = parse_plan('{"thought": "test", "done": false, "action": {"tool": "echo", "args": {"msg": "ok"}}}')
        assert plan is not None
        assert plan["thought"] == "test"
        assert plan["action"]["tool"] == "echo"

    def test_parse_invalid_json(self):
        plan = parse_plan("not json at all")
        assert plan is None

    def test_parse_empty(self):
        plan = parse_plan("")
        assert plan is None

    def test_validate_valid_plan(self, registry):
        plan = {"thought": "x", "done": False, "action": {"tool": "echo", "args": {}}}
        assert validate_plan(plan, registry) is None

    def test_validate_missing_action(self, registry):
        plan = {"thought": "x", "done": False}
        assert validate_plan(plan, registry) is not None

    def test_validate_unknown_tool(self, registry):
        plan = {"thought": "x", "done": False, "action": {"tool": "nope", "args": {}}}
        assert validate_plan(plan, registry) is not None

    def test_done_plan(self, registry):
        plan = {"thought": "x", "done": True, "final": "all good"}
        assert validate_plan(plan, registry) is None

    def test_build_summary_prompt(self):
        prompt = build_summary_prompt("Do X", ["1. done"])
        assert "Do X" in prompt
        assert "1. done" in prompt


class TestExecutor:
    def test_execute_success(self, registry):
        executor = Executor(registry)
        ctx = ToolContext(username="test")
        result = executor.execute_step("echo", {"msg": "hi"}, ctx)
        assert result.observation == "hi"
        assert result.status == "success"

    def test_execute_failure(self, registry):
        executor = Executor(registry)
        ctx = ToolContext(username="test")
        result = executor.execute_step("fail", {}, ctx)
        assert result.status == "error"
        assert "intentional failure" in result.observation

    def test_confirmation_rejected(self, registry):
        executor = Executor(registry, confirm_callback=lambda n, a: False)
        ctx = ToolContext(username="test")
        result = executor.execute_step("confirm_me", {}, ctx)
        assert result.status == "cancelled"

    def test_confirmation_accepted(self, registry):
        executor = Executor(registry, confirm_callback=lambda n, a: True)
        ctx = ToolContext(username="test")
        result = executor.execute_step("confirm_me", {}, ctx)
        assert result.status == "success"
        assert result.observation == "confirmed"


class TestFormatObservation:
    def test_format(self):
        obs = format_observation(1, "echo", "success", "hello")
        assert obs == "1. echo [success]: hello"


class TestAgentIntegration:
    def test_agent_state_machine(self, registry):
        from core.agent.agent import Agent, AgentState

        agent = Agent(registry, ai_complete=lambda prompt, username=None: '{"thought": "x", "done": true, "final": "ok"}')
        ctx = ToolContext(username="test")
        result = agent.run("do something", ctx)
        assert "ok" in result
        assert agent.state == AgentState.COMPLETED

    def test_agent_failed_planning(self, registry):
        from core.agent.agent import Agent, AgentState

        agent = Agent(registry, ai_complete=lambda prompt, username=None: "invalid json")
        ctx = ToolContext(username="test")
        result = agent.run("do something", ctx)
        assert agent.state == AgentState.FAILED

    def test_agent_status(self, registry):
        from core.agent.agent import Agent

        agent = Agent(registry, ai_complete=lambda prompt, username=None: "{}")
        ctx = ToolContext(username="test")
        agent.run("do something", ctx)
        status = agent.get_status()
        assert "task_id" in status
        assert "state" in status
        assert status["objective"] == "do something"


class TestOrchestratorModule:
    def test_init_core_with_orchestrator(self):
        from core import init_core

        c = init_core(reload_config=True)
        assert c.has("agent_orchestrator")
        assert c.has("tool_registry")

    def test_orchestrator_registry_empty(self):
        from core import init_core

        c = init_core(reload_config=True)
        orch = c.resolve("agent_orchestrator")
        assert len(orch.registry) == 0

    def test_orchestrator_ai_complete_fallback(self):
        from core import init_core

        c = init_core(reload_config=True)
        orch = c.resolve("agent_orchestrator")
        complete_fn = orch._get_ai_complete()
        assert callable(complete_fn)
