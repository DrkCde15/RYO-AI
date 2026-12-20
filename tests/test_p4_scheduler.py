"""Testes do scheduler persistente (Fase 4)."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from core.database.repositories.scheduler_repository import SchedulerRepository
from core.events import EventBus, Events
from core.scheduler.errors import (
    SchedulerJobNotFoundError,
    SchedulerJobStateError,
    SchedulerValidationError,
)
from core.scheduler.schedule import (
    compute_next_run,
    format_iso,
    next_cron_occurrence,
    parse_cron,
    parse_iso,
    utc_now,
    validate_schedule,
)
from core.scheduler.service import SchedulerService


@pytest.fixture
def p4_db(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "scheduler_p4.sqlite3"))
    from core.database.connection import reset_memory_connections
    from core.database.schema import criar_tabelas

    reset_memory_connections()
    criar_tabelas()
    yield tmp_path
    reset_memory_connections()


def _make_service(
    *,
    runner=None,
    event_bus=None,
    auto_start=False,
    max_workers=2,
    poll_interval=0.1,
) -> SchedulerService:
    return SchedulerService(
        SchedulerRepository(),
        runner=runner or (lambda job: {"ok": True}),
        event_bus=event_bus,
        max_workers=max_workers,
        poll_interval=poll_interval,
        auto_start=auto_start,
    )


def _create_job(service: SchedulerService, username: str = "alice", **overrides):
    data = {
        "username": username,
        "name": "Job de teste",
        "job_type": "workflow",
        "payload": {"workflow_id": "wf-1"},
        "schedule_kind": "interval",
        "interval_seconds": 3600,
        "enabled": True,
    }
    data.update(overrides)
    return service.create_job(**data)


class TestSchedule:
    def test_parse_cron_and_errors(self):
        parsed = parse_cron("*/15 9-17 * * 1-5")
        assert parsed["minute"] == {0, 15, 30, 45}
        assert parsed["hour"] == set(range(9, 18))
        assert parsed["day_of_month"] == set(range(1, 32))
        assert parsed["month"] == set(range(1, 13))
        assert parsed["day_of_week"] == {1, 2, 3, 4, 5}
        assert parsed["day_of_month_restricted"] is False
        assert parsed["day_of_week_restricted"] is True

        assert parse_cron("5,10 1,2 3 4 0-6")["minute"] == {5, 10}
        assert parse_cron("0 0 * * 7")["day_of_week"] == {0}

        for bad in (
            "",
            "* * * *",
            "* * * * * *",
            "60 * * * *",
            "* 24 * * *",
            "* * 0 * *",
            "* * * 13 *",
            "* * * * 8",
            "*/0 * * * *",
            "1-0 * * * *",
            "1,2, * * * *",
            "abc * * * *",
            "*/ * * * *",
        ):
            with pytest.raises(SchedulerValidationError):
                parse_cron(bad)

    def test_cron_next_occurrence_dom_dow_and_step(self):
        # 2026-01-04 é domingo; próxima segunda 12h é 2026-01-05.
        after = datetime(2026, 1, 4, 13, 0, tzinfo=timezone.utc)
        nxt = next_cron_occurrence("0 12 * * 1", after)
        assert nxt == datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)

        # Domingo pode ser 7 (normalizado para 0).
        saturday = datetime(2026, 1, 3, 12, 0, tzinfo=timezone.utc)
        assert next_cron_occurrence("0 0 * * 7", saturday) == datetime(
            2026, 1, 4, 0, 0, tzinfo=timezone.utc
        )

        # DOM e DOW restritos usam OR (padrão cron).
        tuesday = datetime(2026, 1, 6, 0, 0, tzinfo=timezone.utc)
        # Próxima segunda (12) antes do dia 15.
        assert next_cron_occurrence("0 0 15 * 1", tuesday) == datetime(
            2026, 1, 12, 0, 0, tzinfo=timezone.utc
        )

        # Passo "a/n" inicia em a e vai até o máximo.
        base = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
        assert next_cron_occurrence("5/20 * * * *", base) == datetime(
            2026, 1, 1, 0, 5, tzinfo=timezone.utc
        )
        assert next_cron_occurrence("*/15 * * * *", base) == datetime(
            2026, 1, 1, 0, 15, tzinfo=timezone.utc
        )

        impossible = datetime(2026, 1, 1, tzinfo=timezone.utc)
        with pytest.raises(SchedulerValidationError):
            next_cron_occurrence("0 0 31 2 *", impossible)

    def test_validate_schedule_and_iso_helpers(self):
        base = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        interval = validate_schedule(
            schedule_kind="interval", interval_seconds=90, after=base
        )
        assert interval["next_run_at"] == format_iso(base + timedelta(seconds=90))
        assert interval["interval_seconds"] == 90
        assert interval["cron_expression"] == ""
        assert interval["run_at"] == ""

        cron = validate_schedule(
            schedule_kind="cron", cron_expression="  */5   * * * * ", after=base
        )
        assert cron["cron_expression"] == "*/5 * * * *"
        assert parse_iso(cron["next_run_at"]) == base + timedelta(minutes=5)

        target = base + timedelta(hours=2)
        once = validate_schedule(
            schedule_kind="once", run_at=target.isoformat(), after=base
        )
        assert parse_iso(once["run_at"]) == target
        assert parse_iso(once["next_run_at"]) == target

        assert parse_iso("2026-01-01T12:00:00Z") == base
        naive = parse_iso("2026-01-01T12:00:00")
        assert naive.tzinfo == timezone.utc
        assert format_iso(naive) == "2026-01-01T12:00:00.000000+00:00"
        formatted = format_iso(base)
        assert parse_iso(formatted) == base

        with pytest.raises(SchedulerValidationError):
            parse_iso("")
        with pytest.raises(SchedulerValidationError):
            parse_iso("nao-e-data")
        with pytest.raises(SchedulerValidationError):
            validate_schedule(schedule_kind="cron", cron_expression="", after=base)
        with pytest.raises(SchedulerValidationError):
            validate_schedule(schedule_kind="interval", interval_seconds=0, after=base)
        with pytest.raises(SchedulerValidationError):
            validate_schedule(
                schedule_kind="interval",
                interval_seconds=366 * 24 * 3600 + 1,
                after=base,
            )
        with pytest.raises(SchedulerValidationError):
            validate_schedule(
                schedule_kind="interval", interval_seconds="x", after=base
            )  # type: ignore[arg-type]
        with pytest.raises(SchedulerValidationError):
            validate_schedule(schedule_kind="once", run_at=base.isoformat(), after=base)
        with pytest.raises(SchedulerValidationError):
            validate_schedule(schedule_kind="weird", after=base)
        with pytest.raises(SchedulerValidationError):
            compute_next_run("weird")

        assert compute_next_run("interval", after=base, interval_seconds=10) == (
            base + timedelta(seconds=10)
        )
        assert compute_next_run(
            "cron", after=base, cron_expression="0 12 * * *"
        ) == base + timedelta(days=1)


class TestSchedulerService:
    def test_crud_persistence_events_and_validation(self, p4_db):
        bus = EventBus()
        events: list[str] = []
        for name in (
            Events.SCHEDULER_JOB_CREATED,
            Events.SCHEDULER_JOB_UPDATED,
            Events.SCHEDULER_JOB_DELETED,
        ):
            bus.subscribe(name, lambda event: events.append(event.name))
        service = _make_service(event_bus=bus)

        job = _create_job(service, name="  Meu job  ")
        assert job["name"] == "Meu job"
        assert job["username"] == "alice"
        assert job["job_type"] == "workflow"
        assert job["payload"] == {"workflow_id": "wf-1"}
        assert job["schedule_kind"] == "interval"
        assert job["interval_seconds"] == 3600
        assert job["enabled"] is True
        assert job["status"] == "active"
        assert job["run_count"] == 0
        assert parse_iso(job["next_run_at"]) > utc_now()
        assert events == [Events.SCHEDULER_JOB_CREATED]

        disabled = _create_job(service, name="Desligado", enabled=False)
        assert disabled["enabled"] is False
        assert disabled["status"] == "disabled"
        assert service.list_jobs_for_user("alice")[0]["id"] in {job["id"], disabled["id"]}
        assert service.list_jobs_for_user("bob") == []
        assert len(service.list_jobs()) == 2
        assert service.get_job(job["id"])["name"] == "Meu job"

        updated = service.update_job(
            job["id"],
            name="Renomeado",
            schedule_kind="cron",
            cron_expression="0 8 * * *",
        )
        assert updated["name"] == "Renomeado"
        assert updated["schedule_kind"] == "cron"
        assert updated["cron_expression"] == "0 8 * * *"
        assert updated["interval_seconds"] == 0
        assert updated["status"] == "active"
        assert events[-1] == Events.SCHEDULER_JOB_UPDATED

        toggled = service.update_job(job["id"], enabled=False)
        assert toggled["status"] == "disabled"
        assert toggled["enabled"] is False
        reenabled = service.update_job(job["id"], enabled=True)
        assert reenabled["status"] == "active"
        assert parse_iso(reenabled["next_run_at"]) > utc_now()

        payload_update = service.update_job(
            job["id"], payload={"workflow_id": "wf-2", "extra": 1}
        )
        assert payload_update["payload"] == {"workflow_id": "wf-2", "extra": 1}

        # Nova instância do serviço lê os mesmos dados do SQLite.
        other = _make_service()
        assert {j["id"] for j in other.list_jobs()} == {job["id"], disabled["id"]}

        service.delete_job(job["id"])
        assert events[-1] == Events.SCHEDULER_JOB_DELETED
        with pytest.raises(SchedulerJobNotFoundError):
            service.get_job(job["id"])
        with pytest.raises(SchedulerJobNotFoundError):
            service.update_job(job["id"], name="x")
        with pytest.raises(SchedulerJobNotFoundError):
            service.delete_job(job["id"])
        with pytest.raises(SchedulerJobNotFoundError):
            service.list_runs(job["id"])

    def test_validation_errors(self, p4_db):
        service = _make_service()
        with pytest.raises(SchedulerValidationError):
            _create_job(service, name="   ")
        with pytest.raises(SchedulerValidationError):
            _create_job(service, name="x" * 121)
        with pytest.raises(SchedulerValidationError):
            _create_job(service, username="")
        with pytest.raises(SchedulerValidationError):
            _create_job(service, job_type="shell")
        with pytest.raises(SchedulerValidationError):
            _create_job(service, payload=["nao", "dict"])
        with pytest.raises(SchedulerValidationError):
            _create_job(service, payload={})
        with pytest.raises(SchedulerValidationError):
            _create_job(service, payload={"workflow_id": ""})
        with pytest.raises(SchedulerValidationError):
            _create_job(service, payload={"workflow_id": "x" * 129})
        with pytest.raises(SchedulerValidationError):
            _create_job(service, schedule_kind="interval", interval_seconds=0)
        with pytest.raises(SchedulerValidationError):
            _create_job(service, schedule_kind="cron", cron_expression="invalida")
        with pytest.raises(SchedulerValidationError):
            _create_job(
                service,
                schedule_kind="once",
                run_at=(utc_now() - timedelta(minutes=5)).isoformat(),
            )

        job = _create_job(service)
        with pytest.raises(SchedulerValidationError):
            service.update_job(job["id"], name="")
        with pytest.raises(SchedulerValidationError):
            service.update_job(job["id"], name="x" * 121)
        with pytest.raises(SchedulerValidationError):
            service.update_job(job["id"], payload={})

    def test_manual_run_success_failure_once_and_history(self, p4_db):
        bus = EventBus()
        events: list[str] = []
        for name in (
            Events.SCHEDULER_JOB_STARTED,
            Events.SCHEDULER_JOB_FINISHED,
        ):
            bus.subscribe(name, lambda event: events.append(event.name))
        calls: list[dict] = []

        def runner(job):
            calls.append(dict(job))
            if job["payload"]["workflow_id"] == "fail":
                raise RuntimeError("falha controlada")
            return {"run_id": "wf-run-1", "status": "completed"}

        service = _make_service(runner=runner, event_bus=bus)
        job = _create_job(service, interval_seconds=60)
        run = service.run_job_now(job["id"])
        assert run["job_id"] == job["id"]
        assert run["username"] == "alice"
        assert run["status"] == "success"
        assert run["result"] == json_dumps({"run_id": "wf-run-1", "status": "completed"})
        assert run["error"] == ""
        assert run["duration_ms"] >= 0
        assert calls and calls[0]["id"] == job["id"]
        assert events == [
            Events.SCHEDULER_JOB_STARTED,
            Events.SCHEDULER_JOB_FINISHED,
        ]

        after = service.get_job(job["id"])
        assert after["run_count"] == 1
        assert after["failure_count"] == 0
        assert after["last_status"] == "success"
        assert after["last_run_at"]
        assert after["status"] == "active"
        assert after["enabled"] is True
        runs = service.list_runs(job["id"])
        assert len(runs) == 1 and runs[0]["id"] == run["id"]

        failing = _create_job(
            service, name="Falha", payload={"workflow_id": "fail"}, schedule_kind="once",
            run_at=(utc_now() + timedelta(seconds=30)).isoformat(),
        )
        failed = service.run_job_now(failing["id"])
        assert failed["status"] == "failed"
        assert "falha controlada" in failed["error"]
        assert failed["result"] == ""
        failed_job = service.get_job(failing["id"])
        assert failed_job["failure_count"] == 1
        assert failed_job["last_status"] == "failed"
        assert failed_job["last_error"] == "falha controlada"
        # once com falha termina desabilitado e não é reexecutável.
        assert failed_job["enabled"] is False
        assert failed_job["status"] == "failed"
        with pytest.raises(SchedulerJobStateError):
            service.run_job_now(failing["id"])

        # Job de intervalo com falha segue ativo e pode rodar manualmente de novo.
        failing_interval = _create_job(
            service,
            name="Falha intervalo",
            payload={"workflow_id": "fail"},
            interval_seconds=60,
        )
        assert service.run_job_now(failing_interval["id"])["status"] == "failed"
        assert service.run_job_now(failing_interval["id"])["status"] == "failed"
        assert service.get_job(failing_interval["id"])["failure_count"] == 2
        assert service.get_job(failing_interval["id"])["status"] == "active"

        # Job desabilitado não roda manualmente.
        disabled = _create_job(service, name="Off", enabled=False)
        with pytest.raises(SchedulerJobStateError):
            service.run_job_now(disabled["id"])

        # Job em execução não pode ser editado/removido/rodado de novo.
        service.repository.update_job(job["id"], {"status": "running"})
        with pytest.raises(SchedulerJobStateError):
            service.update_job(job["id"], name="x")
        with pytest.raises(SchedulerJobStateError):
            service.delete_job(job["id"])
        with pytest.raises(SchedulerJobStateError):
            service.run_job_now(job["id"])

    def test_runner_none_and_none_result(self, p4_db):
        repo = SchedulerRepository()
        service = SchedulerService(repo, runner=None)
        job = _create_job(service)
        run = service.run_job_now(job["id"])
        assert run["status"] == "failed"
        assert "runner não configurado" in run["error"]

        service.set_runner(lambda j: None)
        job2 = _create_job(service, name="Vazio")
        run2 = service.run_job_now(job2["id"])
        assert run2["status"] == "success"
        assert run2["result"] == ""

        service.set_runner(lambda j: "texto direto")
        job3 = _create_job(service, name="Texto")
        run3 = service.run_job_now(job3["id"])
        assert run3["result"] == "texto direto"

    def test_due_jobs_execution_once_and_interval(self, p4_db):
        service = _make_service()
        now = utc_now()

        once = _create_job(
            service,
            name="Uma vez",
            schedule_kind="once",
            run_at=(now + timedelta(seconds=10)).isoformat(),
        )
        interval = _create_job(service, name="Intervalo", interval_seconds=30)
        service.repository.update_job(
            interval["id"], {"next_run_at": format_iso(now + timedelta(seconds=5))}
        )
        future = _create_job(
            service,
            name="Futuro",
            schedule_kind="once",
            run_at=(now + timedelta(hours=1)).isoformat(),
        )

        # Antes do vencimento: nada executa.
        assert service.run_due_jobs(now=now, wait=True) == []

        runs = service.run_due_jobs(now=now + timedelta(seconds=15), wait=True)
        assert len(runs) == 2
        assert all(run["status"] == "success" for run in runs)

        once_job = service.get_job(once["id"])
        assert once_job["status"] == "completed"
        assert once_job["enabled"] is False
        assert once_job["run_count"] == 1
        assert once_job["last_status"] == "success"
        assert len(service.list_runs(once["id"])) == 1

        interval_job = service.get_job(interval["id"])
        assert interval_job["status"] == "active"
        assert interval_job["enabled"] is True
        assert interval_job["run_count"] == 1
        assert parse_iso(interval_job["next_run_at"]) > now + timedelta(seconds=15)
        assert len(service.list_runs(interval["id"])) == 1

        future_job = service.get_job(future["id"])
        assert future_job["status"] == "active"
        assert future_job["run_count"] == 0
        assert future_job["next_run_at"]

    def test_due_job_failure_and_limit(self, p4_db):
        def runner(job):
            raise ValueError("boom")

        service = _make_service(runner=runner)
        now = utc_now()
        interval = _create_job(service, name="Falha recorrente", interval_seconds=60)
        service.repository.update_job(
            interval["id"], {"next_run_at": format_iso(now - timedelta(seconds=1))}
        )
        once = _create_job(
            service,
            name="Falha única",
            schedule_kind="once",
            run_at=(now + timedelta(hours=1)).isoformat(),
        )
        service.repository.update_job(
            once["id"], {"next_run_at": format_iso(now - timedelta(seconds=1))}
        )

        # limit=1 executa só um job vencido.
        runs = service.run_due_jobs(now=now, wait=True, limit=1)
        assert len(runs) == 1
        remaining = service.run_due_jobs(now=now, wait=True, limit=10)
        assert len(remaining) == 1
        all_runs = runs + remaining
        assert all(run["status"] == "failed" for run in all_runs)
        assert all("boom" in run["error"] for run in all_runs)

        interval_job = service.get_job(interval["id"])
        assert interval_job["failure_count"] == 1
        assert interval_job["last_error"] == "boom"
        assert interval_job["status"] == "active"
        assert parse_iso(interval_job["next_run_at"]) > now

        once_job = service.get_job(once["id"])
        assert once_job["status"] == "failed"
        assert once_job["enabled"] is False
        assert once_job["failure_count"] == 1

    def test_atomic_claim_only_once(self, p4_db):
        service = _make_service()
        job = _create_job(service)
        repo = service.repository
        claimed_at = format_iso()

        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(
                executor.map(
                    lambda _: repo.claim_job(job["id"], claimed_at), range(8)
                )
            )
        assert sum(1 for item in results if item) == 1
        assert service.get_job(job["id"])["status"] == "running"

        # Job em running não é candidato nem pode ser reivindicado de novo.
        assert repo.list_due_candidates(format_iso(utc_now() + timedelta(days=1))) == []
        assert repo.claim_job(job["id"], claimed_at) is False

    def test_recover_interrupted_and_restart(self, p4_db):
        service = _make_service()
        enabled = _create_job(service, name="Ativo")
        disabled = _create_job(service, name="Desligado", enabled=False)
        repo = service.repository
        repo.update_job(enabled["id"], {"status": "running"})
        repo.update_job(disabled["id"], {"status": "running"})
        run1 = repo.create_run({
            "id": "run-1",
            "job_id": enabled["id"],
            "username": "alice",
            "status": "running",
            "scheduled_for": format_iso(),
            "started_at": format_iso(),
        })
        assert run1["status"] == "running"

        recovered = service.recover_interrupted()
        assert recovered == 2
        enabled_after = service.get_job(enabled["id"])
        assert enabled_after["status"] == "active"
        assert enabled_after["last_error"] == "interrupted"
        disabled_after = service.get_job(disabled["id"])
        assert disabled_after["status"] == "disabled"
        assert disabled_after["last_error"] == "interrupted"
        runs = service.list_runs(enabled["id"])
        assert runs[0]["status"] == "failed"
        assert runs[0]["error"] == "interrupted"
        assert runs[0]["finished_at"]
        # Idempotente: nada mais em running.
        assert service.recover_interrupted() == 0

    def test_start_stop_and_health(self, p4_db):
        service = _make_service(poll_interval=0.05)
        job = _create_job(service)
        # Job agendado para o passado para o loop executar.
        service.repository.update_job(
            job["id"], {"next_run_at": format_iso(utc_now() - timedelta(seconds=1))}
        )
        health = service.health()
        assert health["running"] is False
        assert health["jobs"] == 1
        assert health["active_jobs"] == 1
        assert health["running_jobs"] == 0
        assert health["max_workers"] == 2
        assert health["poll_interval_seconds"] == 0.05

        service.start()
        service.start()  # idempotente
        assert service.running is True
        deadline = utc_now() + timedelta(seconds=3)
        while utc_now() < deadline:
            if service.get_job(job["id"])["run_count"] >= 1:
                break
            time.sleep(0.02)
        assert service.get_job(job["id"])["run_count"] >= 1
        assert service.get_job(job["id"])["last_status"] == "success"
        service.stop()
        assert service.running is False
        # stop idempotente
        service.stop()

    def test_auto_start_and_module_workflow_runner(self, p4_db):
        started = _make_service(auto_start=True, poll_interval=5.0)
        try:
            _create_job(started, name="Auto", schedule_kind="once",
                        run_at=(utc_now() + timedelta(hours=1)).isoformat())
            assert started.running is True
        finally:
            started.stop()

        from core.scheduler.module import SchedulerModule

        runs = []

        class FakeWorkflowService:
            def run_workflow(self, workflow_id):
                runs.append(workflow_id)
                return {"id": "r1", "status": "completed"}

        class FakeContainer:
            def __init__(self):
                self.services = {"workflow_service": FakeWorkflowService()}
                self.settings = SimpleNamespace(
                    scheduler_max_workers=2,
                    scheduler_poll_interval_seconds=5.0,
                )
                self.event_bus = EventBus()

            def resolve(self, name):
                if name in self.services:
                    return self.services[name]
                raise KeyError(name)

            def register(self, name, instance):
                self.services[name] = instance

        module = SchedulerModule(FakeContainer())
        module.init()
        try:
            job = module.create_workflow_job(
                "alice",
                workflow_id="wf-module",
                name="Via módulo",
                schedule_kind="interval",
                interval_seconds=600,
            )
            assert job["payload"] == {"workflow_id": "wf-module"}
            result = module.service.run_job_now(job["id"])
            assert result["status"] == "success"
            assert '"workflow_id": "wf-module"' in result["result"]
            assert runs == ["wf-module"]
        finally:
            module.stop()

        # Workflow falho -> runner do módulo falha.
        class FailingWorkflowService:
            def run_workflow(self, workflow_id):
                return {"id": "r2", "status": "failed", "error": "passo x falhou"}

        container = FakeContainer()
        container.services["workflow_service"] = FailingWorkflowService()
        module2 = SchedulerModule(container)
        module2.init()
        job2 = module2.create_workflow_job(
            "alice",
            workflow_id="wf-fail",
            schedule_kind="interval",
            interval_seconds=600,
        )
        failed = module2.service.run_job_now(job2["id"])
        assert failed["status"] == "failed"
        assert "passo x falhou" in failed["error"]
        module2.stop()

        # Sem workflow_service o runner falha.
        container3 = FakeContainer()
        container3.services.pop("workflow_service")
        module3 = SchedulerModule(container3)
        module3.init()
        try:
            with pytest.raises(RuntimeError):
                module3._run_job({"job_type": "workflow", "payload": {"workflow_id": "x"}})
            with pytest.raises(ValueError):
                module3._run_job({"job_type": "outro", "payload": {}})
            with pytest.raises(ValueError):
                module3._run_job({"job_type": "workflow", "payload": {}})
        finally:
            module3.stop()


def json_dumps(value) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, default=str)
