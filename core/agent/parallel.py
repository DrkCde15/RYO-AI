"""Execução paralela controlada de subtarefas com dependências (DAG).

Garantias:

- concorrência máxima limitada por ``max_parallel`` (teto rígido);
- dependências respeitadas (uma tarefa só inicia após todas as dependências
  concluírem; dependentes de falha são marcados ``skipped``);
- cancelamento cooperativo propagado via ``CancellationToken`` filho;
- timeout por subtarefa cancela o token filho e marca ``timeout``;
- políticas ``continue`` (tarefas independentes seguem) e ``fail_fast``
  (nenhuma nova tarefa inicia após falha/timeout);
- resultados e eventos emitidos de forma determinística pela thread
  coordenadora.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from core.agent.cancellation import CancellationToken
from core.agent.errors import SchedulerError

logger = logging.getLogger(__name__)

HARD_MAX_PARALLEL = 8
DEFAULT_MAX_PARALLEL = 4
VALID_FAILURE_POLICIES = ("continue", "fail_fast")


@dataclass(frozen=True)
class ScheduledTask:
    item_id: str
    depends_on: tuple[str, ...] = ()


@dataclass
class ScheduledResult:
    item_id: str
    status: str
    value: Any = None
    error: str = ""
    duration_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "status": self.status,
            "value": self.value,
            "error": self.error,
            "duration_ms": self.duration_ms,
        }


@dataclass
class SchedulerReport:
    results: dict[str, ScheduledResult]
    state: str
    max_observed_parallel: int = 0
    cancelled: bool = False
    order: list[str] = field(default_factory=list)


class _ActiveTask:
    __slots__ = ("task", "token", "thread", "started")

    def __init__(self, task: ScheduledTask, token: CancellationToken, thread: threading.Thread, started: float):
        self.task = task
        self.token = token
        self.thread = thread
        self.started = started


class ParallelScheduler:
    def __init__(
        self,
        *,
        max_parallel: int = DEFAULT_MAX_PARALLEL,
        failure_policy: str = "continue",
        timeout_seconds: float | None = None,
        hard_limit: int = HARD_MAX_PARALLEL,
        cancel_grace_seconds: float = 0.1,
    ) -> None:
        if failure_policy not in VALID_FAILURE_POLICIES:
            raise SchedulerError(
                "failure_policy inválida; use 'continue' ou 'fail_fast'."
            )
        if timeout_seconds is not None and float(timeout_seconds) <= 0:
            raise SchedulerError("timeout_seconds deve ser maior que zero.")
        self._hard_limit = max(1, int(hard_limit))
        self._max_parallel = max(1, min(int(max_parallel), self._hard_limit))
        self._failure_policy = failure_policy
        self._timeout_seconds = (
            float(timeout_seconds) if timeout_seconds is not None else None
        )
        self._cancel_grace_seconds = max(0.0, float(cancel_grace_seconds))

    @property
    def max_parallel(self) -> int:
        return self._max_parallel

    @property
    def failure_policy(self) -> str:
        return self._failure_policy

    @staticmethod
    def _validate(items: list[ScheduledTask]) -> dict[str, ScheduledTask]:
        by_id: dict[str, ScheduledTask] = {}
        for item in items:
            item_id = str(item.item_id or "").strip()
            if not item_id:
                raise SchedulerError("Subtarefa sem identificador.")
            if item_id in by_id:
                raise SchedulerError(f"Identificador de subtarefa duplicado: {item_id}")
            clean_deps = tuple(str(dep).strip() for dep in item.depends_on)
            by_id[item_id] = ScheduledTask(item_id=item_id, depends_on=clean_deps)
        for item in by_id.values():
            for dep in item.depends_on:
                if dep == item.item_id:
                    raise SchedulerError(
                        f"Subtarefa {item.item_id} depende de si mesma."
                    )
                if dep not in by_id:
                    raise SchedulerError(
                        f"Subtarefa {item.item_id} depende de item desconhecido: {dep}"
                    )
        # Detecção de ciclo (Kahn)
        in_degree = {item_id: 0 for item_id in by_id}
        dependents: dict[str, list[str]] = {item_id: [] for item_id in by_id}
        for item in by_id.values():
            unique_deps = set(item.depends_on)
            in_degree[item.item_id] = len(unique_deps)
            for dep in unique_deps:
                dependents[dep].append(item.item_id)
        queue = [item_id for item_id, degree in in_degree.items() if degree == 0]
        visited = 0
        while queue:
            current = queue.pop(0)
            visited += 1
            for dependent in dependents[current]:
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    queue.append(dependent)
        if visited != len(by_id):
            raise SchedulerError("Dependências cíclicas entre subtarefas.")
        return by_id

    def run(
        self,
        items: list[ScheduledTask],
        runner: Callable[[str, CancellationToken], Any],
        *,
        cancel_token: CancellationToken | None = None,
        timeout_seconds: float | None = None,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> SchedulerReport:
        effective_timeout = (
            float(timeout_seconds)
            if timeout_seconds is not None
            else self._timeout_seconds
        )
        if effective_timeout is not None and effective_timeout <= 0:
            raise SchedulerError("timeout_seconds deve ser maior que zero.")
        by_id = self._validate(items)
        token = cancel_token or CancellationToken()
        condition = threading.Condition()
        done_results: dict[str, tuple[Any, BaseException | None, float]] = {}
        ordered_ids = [str(item.item_id or "").strip() for item in items]

        def emit(name: str, data: dict[str, Any]) -> None:
            if on_event is None:
                return
            try:
                on_event(name, data)
            except Exception:
                logger.debug("Falha ao emitir evento do scheduler %s", name, exc_info=True)

        def run_worker(item_id: str, child_token: CancellationToken) -> None:
            started = time.monotonic()
            value: Any = None
            error: BaseException | None = None
            try:
                value = runner(item_id, child_token)
            except BaseException as exc:  # noqa: BLE001 - convertido em resultado
                error = exc
            duration_ms = (time.monotonic() - started) * 1000.0
            with condition:
                done_results[item_id] = (value, error, duration_ms)
                condition.notify_all()

        pending: list[ScheduledTask] = [by_id[item_id] for item_id in ordered_ids]
        running: dict[str, _ActiveTask] = {}
        results: dict[str, ScheduledResult] = {}
        order = ordered_ids
        max_observed = 0
        cancelled = False
        fail_fast_triggered = False
        all_threads: list[threading.Thread] = []

        def record_result(item_id: str, status: str, **kwargs: Any) -> None:
            result = ScheduledResult(item_id=item_id, status=status, **kwargs)
            results[item_id] = result
            emit(
                "subtask.finished",
                {
                    "subtask_id": item_id,
                    "status": status,
                    "value": result.value,
                    "error": result.error,
                    "duration_ms": result.duration_ms,
                },
            )

        try:
            while True:
                # 1. Coleta conclusões das threads em andamento.
                with condition:
                    finished = [
                        (item_id, payload)
                        for item_id, payload in done_results.items()
                        if item_id in running
                    ]
                for item_id, (value, error, duration_ms) in finished:
                    with condition:
                        done_results.pop(item_id, None)
                    active = running.pop(item_id)
                    if active.token.cancelled:
                        record_result(
                            item_id,
                            "cancelled",
                            error="Execução cancelada.",
                            duration_ms=duration_ms,
                        )
                    elif error is not None:
                        record_result(
                            item_id,
                            "failed",
                            error=str(error) or type(error).__name__,
                            duration_ms=duration_ms,
                        )
                    else:
                        record_result(
                            item_id,
                            "completed",
                            value=value,
                            duration_ms=duration_ms,
                        )

                # 2. Timeout por subtarefa.
                if effective_timeout is not None:
                    now = time.monotonic()
                    for item_id, active in list(running.items()):
                        elapsed = now - active.started
                        if elapsed >= effective_timeout:
                            with condition:
                                already_finished = item_id in done_results
                            if already_finished:
                                # Resultado já disponível: será coletado como
                                # concluído/falho no próximo ciclo.
                                continue
                            active.token.cancel()
                            running.pop(item_id, None)
                            with condition:
                                done_results.pop(item_id, None)
                            record_result(
                                item_id,
                                "timeout",
                                error=(
                                    "Tempo limite da subtarefa excedido "
                                    f"({effective_timeout:.2f}s)."
                                ),
                                duration_ms=elapsed * 1000.0,
                            )

                # 3. Cancelamento externo do lote inteiro.
                if token.cancelled and not cancelled:
                    cancelled = True
                    for active in running.values():
                        active.token.cancel()
                    for item_id, active in list(running.items()):
                        running.pop(item_id, None)
                        with condition:
                            done_results.pop(item_id, None)
                        record_result(
                            item_id,
                            "cancelled",
                            error="Execução cancelada.",
                            duration_ms=(time.monotonic() - active.started) * 1000.0,
                        )
                    for task in pending:
                        record_result(
                            task.item_id,
                            "cancelled",
                            error="Execução cancelada.",
                        )
                    pending.clear()
                    break

                # 4. Política fail_fast após falha/timeout.
                if self._failure_policy == "fail_fast" and not fail_fast_triggered:
                    if any(
                        result.status in ("failed", "timeout")
                        for result in results.values()
                    ):
                        fail_fast_triggered = True
                        for task in pending:
                            record_result(
                                task.item_id,
                                "skipped",
                                error="Execução interrompida após falha (fail_fast).",
                            )
                        pending.clear()

                # 5. Dependentes de itens não concluídos são pulados.
                changed = True
                while changed:
                    changed = False
                    remaining: list[ScheduledTask] = []
                    for task in pending:
                        failed_deps = [
                            dep
                            for dep in task.depends_on
                            if dep in results and results[dep].status != "completed"
                        ]
                        if failed_deps:
                            record_result(
                                task.item_id,
                                "skipped",
                                error=(
                                    "Dependência não concluída: "
                                    + ", ".join(sorted(set(failed_deps)))
                                ),
                            )
                            changed = True
                        else:
                            remaining.append(task)
                    pending = remaining

                # 6. Inicia tarefas prontas respeitando o limite de paralelismo.
                while (
                    pending
                    and len(running) < self._max_parallel
                    and not fail_fast_triggered
                    and not cancelled
                ):
                    ready_index = None
                    for index, task in enumerate(pending):
                        if all(
                            dep in results and results[dep].status == "completed"
                            for dep in task.depends_on
                        ):
                            ready_index = index
                            break
                    if ready_index is None:
                        break
                    task = pending.pop(ready_index)
                    child_token = CancellationToken(parent=token)
                    started = time.monotonic()
                    thread = threading.Thread(
                        target=run_worker,
                        args=(task.item_id, child_token),
                        name=f"ryo-subtask-{task.item_id[:24]}",
                        daemon=True,
                    )
                    active = _ActiveTask(task, child_token, thread, started)
                    running[task.item_id] = active
                    max_observed = max(max_observed, len(running))
                    all_threads.append(thread)
                    emit(
                        "subtask.started",
                        {
                            "subtask_id": task.item_id,
                            "depends_on": list(task.depends_on),
                        },
                    )
                    thread.start()

                if not running and not pending:
                    break

                # 7. Aguarda conclusão ou reavaliação periódica de cancelamento.
                with condition:
                    has_uncollected = any(item_id in done_results for item_id in running)
                    if not has_uncollected:
                        condition.wait(timeout=0.05)

            # 8. Falhas/timeout determinam estado final (cancelamento tem precedência).
            if cancelled:
                state = "cancelled"
            elif all(result.status == "completed" for result in results.values()) and len(results) == len(by_id):
                state = "completed"
            else:
                state = "failed"

            results_order = [
                item_id for item_id in order if item_id in results
            ]
            report = SchedulerReport(
                results={item_id: results[item_id] for item_id in results_order},
                state=state,
                max_observed_parallel=max_observed,
                cancelled=cancelled,
                order=order,
            )
        finally:
            # Threads não cooperativas podem continuar em background (daemon);
            # damos uma janela curta para as cooperativas encerrarem.
            if self._cancel_grace_seconds > 0:
                deadline = time.monotonic() + self._cancel_grace_seconds
                for thread in all_threads:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    if thread.is_alive():
                        thread.join(timeout=remaining)
        return report
