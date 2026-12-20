import {
  useCallback,
  useEffect,
  useState,
  type FormEvent,
} from "react";
import type { ApiClient } from "../api/client";
import { errorMessage } from "../api/client";
import type {
  SchedulerHealthResponse,
  SchedulerJobResponse,
  SchedulerJobRunResponse,
  WorkflowResponse,
} from "../api/types";

interface SchedulerViewProps {
  client: ApiClient | null;
}

type ScheduleKind = "interval" | "cron" | "once";

function describeSchedule(job: SchedulerJobResponse): string {
  if (job.schedule_kind === "interval") {
    return `A cada ${job.interval_seconds}s`;
  }
  if (job.schedule_kind === "cron") {
    return `Cron: ${job.cron_expression}`;
  }
  return `Uma vez em ${job.run_at}`;
}

export function SchedulerView({ client }: SchedulerViewProps) {
  const [jobs, setJobs] = useState<SchedulerJobResponse[]>([]);
  const [health, setHealth] = useState<SchedulerHealthResponse | null>(null);
  const [workflows, setWorkflows] = useState<WorkflowResponse[]>([]);
  const [runs, setRuns] = useState<SchedulerJobRunResponse[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [workflowId, setWorkflowId] = useState("");
  const [jobName, setJobName] = useState("");
  const [scheduleKind, setScheduleKind] = useState<ScheduleKind>("interval");
  const [intervalSeconds, setIntervalSeconds] = useState("60");
  const [cronExpression, setCronExpression] = useState("*/5 * * * *");
  const [runAt, setRunAt] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const reloadJobs = useCallback(async () => {
    if (!client) return;
    const [jobsList, healthData] = await Promise.all([
      client.listSchedulerJobs(),
      client.getSchedulerHealth(),
    ]);
    setJobs(jobsList);
    setHealth(healthData);
  }, [client]);

  useEffect(() => {
    let cancelled = false;
    async function init() {
      if (!client) {
        setError("não conectado ao backend");
        return;
      }
      try {
        const workflowsList = await client
          .listWorkflows()
          .catch(() => [] as WorkflowResponse[]);
        await reloadJobs();
        if (cancelled) return;
        setWorkflows(workflowsList);
        setWorkflowId((current) => current || workflowsList[0]?.id || "");
      } catch (err) {
        if (!cancelled) setError(errorMessage(err));
      }
    }
    void init();
    return () => {
      cancelled = true;
    };
  }, [client, reloadJobs]);

  async function createJob(event: FormEvent) {
    event.preventDefault();
    if (!client) return;
    if (!workflowId) {
      setError("Selecione um workflow.");
      return;
    }
    setBusy("create");
    setError("");
    setNotice("");
    try {
      const created = await client.createSchedulerJob({
        name: jobName.trim(),
        job_type: "workflow",
        workflow_id: workflowId,
        schedule_kind: scheduleKind,
        cron_expression: scheduleKind === "cron" ? cronExpression : "",
        interval_seconds:
          scheduleKind === "interval" ? Number(intervalSeconds || "0") : 0,
        run_at: scheduleKind === "once" ? runAt : "",
        enabled,
      });
      setNotice(`Job "${created.name}" criado.`);
      setJobName("");
      await reloadJobs();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function runJob(jobId: string) {
    if (!client) return;
    setBusy(jobId);
    setError("");
    setNotice("");
    try {
      const run = await client.runSchedulerJobNow(jobId);
      setSelectedJobId(jobId);
      setNotice(`Job executado: ${run.status}.`);
      const [runsList] = await Promise.all([
        client.listSchedulerJobRuns(jobId),
        reloadJobs(),
      ]);
      setRuns(runsList);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function toggleJob(job: SchedulerJobResponse) {
    if (!client) return;
    setBusy(job.id);
    setError("");
    setNotice("");
    try {
      const updated = await client.updateSchedulerJob(job.id, {
        enabled: !job.enabled,
      });
      setNotice(
        `Job "${updated.name}" ${updated.enabled ? "ativado" : "desativado"}.`,
      );
      await reloadJobs();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function showRuns(jobId: string) {
    if (!client) return;
    setSelectedJobId(jobId);
    setError("");
    try {
      setRuns(await client.listSchedulerJobRuns(jobId));
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  async function removeJob(jobId: string) {
    if (!client) return;
    setBusy(jobId);
    setError("");
    setNotice("");
    try {
      await client.deleteSchedulerJob(jobId);
      if (selectedJobId === jobId) {
        setSelectedJobId(null);
        setRuns([]);
      }
      setNotice("Job removido.");
      await reloadJobs();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <main className="flex-1 overflow-y-auto p-6">
      <div className="mx-auto max-w-5xl space-y-5">
        <header>
          <h2 className="text-xl font-semibold">Agendador</h2>
          <p className="mt-1 text-sm text-ryo-muted">
            Jobs persistentes de workflow por intervalo, cron ou execução única.
          </p>
        </header>

        {error && (
          <div
            role="alert"
            className="rounded-lg border border-red-800 bg-[#2a1215] px-4 py-3 text-sm text-red-200"
          >
            {error}
          </div>
        )}
        {notice && (
          <p className="rounded-lg border border-emerald-800 bg-[#10261d] px-4 py-3 text-sm text-emerald-200">
            {notice}
          </p>
        )}

        <section
          aria-label="Saúde do agendador"
          data-testid="scheduler-health"
          className="rounded-xl border border-ryo-border bg-ryo-elevated p-4"
        >
          <h3 className="mb-1 text-sm font-semibold">Saúde do agendador</h3>
          {health ? (
            <div className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
              <span
                className={
                  health.running ? "text-emerald-300" : "text-amber-300"
                }
              >
                {health.running ? "Agendador ativo" : "Agendador parado"}
              </span>
              <span>Jobs: {health.jobs}</span>
              <span>Ativos: {health.active_jobs}</span>
              <span>Executando: {health.running_jobs}</span>
              <span>Workers: {health.max_workers}</span>
              <span className="text-ryo-muted">
                Poll: {health.poll_interval_seconds}s
              </span>
            </div>
          ) : (
            <p className="text-sm text-ryo-muted">Carregando…</p>
          )}
        </section>

        <form
          onSubmit={createJob}
          aria-label="Novo agendamento"
          className="rounded-xl border border-ryo-border bg-ryo-elevated p-4"
        >
          <h3 className="mb-3 text-sm font-semibold">Novo agendamento</h3>
          <div className="grid gap-3 md:grid-cols-2">
            <label className="flex flex-col gap-1 text-xs text-ryo-muted">
              Workflow
              <select
                value={workflowId}
                onChange={(event) => setWorkflowId(event.target.value)}
                className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
              >
                {workflows.length === 0 && (
                  <option value="">Nenhum workflow disponível</option>
                )}
                {workflows.map((workflow) => (
                  <option key={workflow.id} value={workflow.id}>
                    {workflow.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1 text-xs text-ryo-muted">
              Nome do job
              <input
                value={jobName}
                onChange={(event) => setJobName(event.target.value)}
                placeholder="ex.: Backup diário"
                className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-ryo-muted">
              Agenda
              <select
                value={scheduleKind}
                onChange={(event) =>
                  setScheduleKind(event.target.value as ScheduleKind)
                }
                className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
              >
                <option value="interval">Intervalo</option>
                <option value="cron">Cron</option>
                <option value="once">Uma vez</option>
              </select>
            </label>
            {scheduleKind === "interval" && (
              <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                Intervalo (segundos)
                <input
                  type="number"
                  min={1}
                  value={intervalSeconds}
                  onChange={(event) => setIntervalSeconds(event.target.value)}
                  className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                />
              </label>
            )}
            {scheduleKind === "cron" && (
              <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                Expressão cron
                <input
                  value={cronExpression}
                  onChange={(event) => setCronExpression(event.target.value)}
                  placeholder="*/5 * * * *"
                  className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 font-mono text-sm text-ryo-text outline-none focus:border-ryo-accent"
                />
              </label>
            )}
            {scheduleKind === "once" && (
              <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                Executar em (ISO)
                <input
                  value={runAt}
                  onChange={(event) => setRunAt(event.target.value)}
                  placeholder="2026-12-31T12:00:00Z"
                  className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 font-mono text-sm text-ryo-text outline-none focus:border-ryo-accent"
                />
              </label>
            )}
          </div>
          <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
            <label className="flex items-center gap-2 text-xs text-ryo-muted">
              <input
                type="checkbox"
                checked={enabled}
                onChange={(event) => setEnabled(event.target.checked)}
              />
              Habilitado
            </label>
            <button
              type="submit"
              disabled={busy !== null}
              className="cursor-pointer rounded-md border-0 bg-ryo-accent px-4 py-2 text-sm font-bold text-[#0b1020] hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Criar job
            </button>
          </div>
        </form>

        <section aria-label="Jobs agendados">
          <h3 className="mb-2 text-base font-semibold">Jobs</h3>
          {jobs.length === 0 ? (
            <p className="text-sm text-ryo-muted">Nenhum job agendado.</p>
          ) : (
            <ul className="space-y-3">
              {jobs.map((job) => (
                <li
                  key={job.id}
                  data-testid={`scheduler-job-${job.id}`}
                  className="rounded-xl border border-ryo-border bg-ryo-elevated p-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1">
                      <h4 className="text-sm font-semibold">{job.name}</h4>
                      <p className="font-mono text-xs text-ryo-muted">
                        {job.id} · {job.status} ·{" "}
                        {job.enabled ? "habilitado" : "desabilitado"}
                      </p>
                      <p className="text-xs text-ryo-accent">
                        {describeSchedule(job)}
                      </p>
                      <p className="text-xs text-ryo-muted">
                        Próxima execução: {job.next_run_at || "—"} · execuções:{" "}
                        {job.run_count} · falhas: {job.failure_count}
                        {job.last_status
                          ? ` · último status: ${job.last_status}`
                          : ""}
                      </p>
                      {job.last_error && (
                        <p className="text-xs text-red-300">
                          Último erro: {job.last_error}
                        </p>
                      )}
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busy !== null || !job.enabled}
                        onClick={() => void runJob(job.id)}
                        className="cursor-pointer rounded-md border-0 bg-ryo-accent px-3 py-1.5 text-xs font-bold text-[#0b1020] hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        Executar agora
                      </button>
                      <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() => void toggleJob(job)}
                        className="cursor-pointer rounded-md border border-ryo-border bg-ryo-bg px-3 py-1.5 text-xs text-ryo-text hover:border-ryo-accent disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {job.enabled ? "Desativar" : "Ativar"}
                      </button>
                      <button
                        type="button"
                        onClick={() => void showRuns(job.id)}
                        className="cursor-pointer rounded-md border border-ryo-border bg-ryo-bg px-3 py-1.5 text-xs text-ryo-text hover:border-ryo-accent"
                      >
                        Ver execuções
                      </button>
                      <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() => void removeJob(job.id)}
                        className="cursor-pointer rounded-md border border-red-900 bg-transparent px-3 py-1.5 text-xs text-red-300 hover:border-red-500 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        Remover
                      </button>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        {selectedJobId && (
          <section
            aria-label="Execuções do job"
            className="rounded-xl border border-ryo-border bg-ryo-elevated p-4"
          >
            <h3 className="mb-2 text-sm font-semibold">
              Execuções de {selectedJobId}
            </h3>
            {runs.length === 0 ? (
              <p className="text-xs text-ryo-muted">Nenhuma execução.</p>
            ) : (
              <ul className="space-y-1.5 text-xs">
                {runs.map((run) => (
                  <li
                    key={run.id}
                    data-testid={`scheduler-run-${run.id}`}
                    className="rounded-md border border-ryo-border bg-ryo-bg px-3 py-2"
                  >
                    <span>
                      <span className="font-mono">{run.id}</span> ·{" "}
                      {run.status} · {run.duration_ms} ms
                    </span>
                    {run.result && (
                      <p className="mt-1 truncate font-mono text-[0.68rem] text-ryo-muted">
                        {run.result}
                      </p>
                    )}
                    {run.error && (
                      <p className="mt-1 text-[0.68rem] text-red-300">
                        {run.error}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}
      </div>
    </main>
  );
}
