import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type FormEvent,
} from "react";
import type { ApiClient } from "../api/client";
import { errorMessage } from "../api/client";
import type {
  ObservabilityMetricResponse,
  ObservabilitySpanResponse,
  ObservabilitySummaryResponse,
} from "../api/types";

interface ObservabilityViewProps {
  client: ApiClient | null;
}

function formatLabels(labels: Record<string, string> | undefined): string {
  const entries = Object.entries(labels ?? {});
  if (entries.length === 0) return "—";
  return entries.map(([key, value]) => `${key}=${value}`).join(", ");
}

function formatMetricValue(metric: ObservabilityMetricResponse): string {
  if (metric.type === "histogram") {
    return `count=${metric.count ?? 0} sum=${metric.sum ?? 0} avg=${
      metric.avg ?? 0
    } min=${metric.min ?? 0} max=${metric.max ?? 0}`;
  }
  return String(metric.value ?? 0);
}

export function ObservabilityView({ client }: ObservabilityViewProps) {
  const [summary, setSummary] = useState<ObservabilitySummaryResponse | null>(
    null,
  );
  const [traces, setTraces] = useState<ObservabilitySpanResponse[]>([]);
  const [metrics, setMetrics] = useState<ObservabilityMetricResponse[]>([]);
  const [traceFilter, setTraceFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [detailTraceId, setDetailTraceId] = useState("");
  const [detailSpans, setDetailSpans] = useState<
    ObservabilitySpanResponse[] | null
  >(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(
    async (name: string, status: string) => {
      if (!client) {
        setError("não conectado ao backend");
        return;
      }
      setLoading(true);
      setError("");
      try {
        const [summaryData, tracesData, metricsData] = await Promise.all([
          client.getObservabilitySummary(),
          client.listObservabilityTraces({
            name: name || undefined,
            status: status || undefined,
          }),
          client.getObservabilityMetrics(),
        ]);
        setSummary(summaryData);
        setTraces(tracesData.spans ?? []);
        setMetrics(metricsData.metrics ?? []);
      } catch (err) {
        setError(errorMessage(err));
      } finally {
        setLoading(false);
      }
    },
    [client],
  );

  useEffect(() => {
    void load("", "");
  }, [load]);

  const traceGroups = useMemo(() => {
    const groups = new Map<string, ObservabilitySpanResponse[]>();
    for (const span of traces) {
      const key = span.trace_id || "(sem trace)";
      const list = groups.get(key) ?? [];
      list.push(span);
      groups.set(key, list);
    }
    return Array.from(groups.entries());
  }, [traces]);

  function applyFilter(event: FormEvent) {
    event.preventDefault();
    setDetailSpans(null);
    setDetailTraceId("");
    void load(traceFilter, statusFilter);
  }

  async function openTrace(traceId: string) {
    if (!client) return;
    setError("");
    try {
      const response = await client.getObservabilityTrace(traceId);
      setDetailTraceId(traceId);
      setDetailSpans(response.spans ?? []);
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  return (
    <main className="flex-1 overflow-y-auto p-6">
      <div className="mx-auto max-w-5xl space-y-5">
        <header className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="text-xl font-semibold">Observabilidade</h2>
            <p className="mt-1 text-sm text-ryo-muted">
              Traces W3C, spans e métricas Prometheus em tempo real.
            </p>
          </div>
          <button
            type="button"
            disabled={loading}
            onClick={() => void load(traceFilter, statusFilter)}
            className="cursor-pointer rounded-md border border-ryo-border bg-ryo-elevated px-3 py-1.5 text-sm text-ryo-text hover:border-ryo-accent disabled:cursor-not-allowed disabled:opacity-50"
          >
            Atualizar
          </button>
        </header>

        {error && (
          <div
            role="alert"
            className="rounded-lg border border-red-800 bg-[#2a1215] px-4 py-3 text-sm text-red-200"
          >
            {error}
          </div>
        )}

        <section
          aria-label="Resumo"
          data-testid="observability-summary"
          className="rounded-xl border border-ryo-border bg-ryo-elevated p-4"
        >
          <h3 className="mb-2 text-sm font-semibold">Resumo</h3>
          {summary ? (
            <div className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
              <span
                className={
                  summary.enabled ? "text-emerald-300" : "text-amber-300"
                }
              >
                {summary.enabled ? "Habilitada" : "Desabilitada"}
              </span>
              <span>Serviço: {summary.service_name}</span>
              <span>Spans em buffer: {summary.spans_buffered}</span>
              <span>Séries de métricas: {summary.metrics_series}</span>
              <span className="text-ryo-muted">
                Exportadores: {summary.exporters}
              </span>
            </div>
          ) : (
            <p className="text-sm text-ryo-muted">Carregando…</p>
          )}
        </section>

        <section
          aria-label="Traces"
          className="rounded-xl border border-ryo-border bg-ryo-elevated p-4"
        >
          <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
            <h3 className="text-sm font-semibold">Traces</h3>
            <form onSubmit={applyFilter} className="flex flex-wrap items-end gap-2">
              <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                Filtrar por nome
                <input
                  value={traceFilter}
                  onChange={(event) => setTraceFilter(event.target.value)}
                  placeholder="ex.: workflow.execute"
                  className="rounded-lg border border-ryo-border bg-ryo-bg px-2.5 py-1.5 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs text-ryo-muted">
                Status
                <select
                  value={statusFilter}
                  onChange={(event) => setStatusFilter(event.target.value)}
                  className="rounded-lg border border-ryo-border bg-ryo-bg px-2.5 py-1.5 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                >
                  <option value="">Todos</option>
                  <option value="ok">ok</option>
                  <option value="error">error</option>
                  <option value="unset">unset</option>
                </select>
              </label>
              <button
                type="submit"
                disabled={loading}
                className="cursor-pointer rounded-lg border-0 bg-ryo-accent px-3 py-1.5 text-sm font-bold text-[#0b1020] hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50"
              >
                Filtrar
              </button>
            </form>
          </div>

          {traceGroups.length === 0 ? (
            <p className="text-sm text-ryo-muted">
              Nenhum trace registrado.
            </p>
          ) : (
            <ul className="space-y-2">
              {traceGroups.map(([traceId, spans]) => (
                <li
                  key={traceId}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2"
                >
                  <div className="min-w-0">
                    <p className="truncate font-mono text-xs text-ryo-accent">
                      {traceId}
                    </p>
                    <p className="truncate text-sm">
                      {spans.map((span) => span.name).join(", ")}
                    </p>
                    <p className="text-xs text-ryo-muted">
                      {spans.length} span(s) ·{" "}
                      {spans.some((span) => span.status === "error")
                        ? "erro"
                        : "ok"}
                    </p>
                  </div>
                  <button
                    type="button"
                    aria-label={`Abrir trace ${traceId}`}
                    onClick={() => void openTrace(traceId)}
                    className="cursor-pointer rounded-md border border-ryo-border bg-ryo-elevated px-3 py-1.5 text-xs text-ryo-text hover:border-ryo-accent"
                  >
                    Ver detalhes
                  </button>
                </li>
              ))}
            </ul>
          )}

          {detailSpans !== null && (
            <section
              aria-label="Detalhes do trace"
              data-testid="trace-detail"
              className="mt-4 border-t border-ryo-border pt-3"
            >
              <h4 className="mb-2 text-sm font-semibold">
                Trace {detailTraceId}
              </h4>
              <ul className="space-y-2">
                {detailSpans.map((span) => (
                  <li
                    key={span.span_id}
                    data-testid={`span-${span.span_id}`}
                    className="rounded-lg border border-ryo-border bg-ryo-bg p-3 text-xs"
                  >
                    <p className="font-semibold">
                      {span.name} · {span.kind} · {span.status} ·{" "}
                      {span.duration_ms} ms
                    </p>
                    {span.error && (
                      <p className="mt-1 text-red-300">{span.error}</p>
                    )}
                    <pre className="mt-1 whitespace-pre-wrap break-words font-mono text-[0.68rem] text-ryo-muted">
                      {JSON.stringify(span.attributes ?? {})}
                    </pre>
                    {(span.events ?? []).length > 0 && (
                      <pre className="mt-1 whitespace-pre-wrap break-words font-mono text-[0.68rem] text-ryo-muted">
                        {JSON.stringify(span.events)}
                      </pre>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}
        </section>

        <section
          aria-label="Métricas"
          className="rounded-xl border border-ryo-border bg-ryo-elevated p-4"
        >
          <h3 className="mb-3 text-sm font-semibold">Métricas</h3>
          {metrics.length === 0 ? (
            <p className="text-sm text-ryo-muted">
              Nenhuma métrica registrada.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table aria-label="Tabela de métricas" className="w-full text-left text-xs">
                <thead className="text-ryo-muted">
                  <tr>
                    <th className="pb-2 pr-3 font-medium">Nome</th>
                    <th className="pb-2 pr-3 font-medium">Tipo</th>
                    <th className="pb-2 pr-3 font-medium">Labels</th>
                    <th className="pb-2 font-medium">Valor</th>
                  </tr>
                </thead>
                <tbody>
                  {metrics.map((metric, index) => (
                    <tr
                      key={`${metric.name}-${metric.type}-${index}`}
                      className="border-t border-ryo-border"
                    >
                      <td className="py-1.5 pr-3 font-mono text-ryo-accent">
                        {metric.name}
                      </td>
                      <td className="py-1.5 pr-3">{metric.type}</td>
                      <td className="py-1.5 pr-3 font-mono text-ryo-muted">
                        {formatLabels(metric.labels)}
                      </td>
                      <td className="py-1.5 font-mono">
                        {formatMetricValue(metric)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </main>
  );
}
