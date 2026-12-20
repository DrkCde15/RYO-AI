import { afterEach, describe, expect, it, vi } from "vitest";
import { jsonResponse } from "../test/http";
import { ApiClient } from "./client";

interface RecordedCall {
  url: string;
  init: RequestInit;
}

function mockFetch(
  handler: (url: string, init: RequestInit) => Promise<unknown> | unknown,
): RecordedCall[] {
  const calls: RecordedCall[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const requestInit = init ?? {};
    calls.push({ url, init: requestInit });
    return (await handler(url, requestInit)) as Response;
  });
  vi.stubGlobal("fetch", fn);
  return calls;
}

function header(init: RequestInit, name: string): string | undefined {
  return (init.headers as Record<string, string> | undefined)?.[name];
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ApiClient Fase 4", () => {
  it("expõe endpoints do marketplace de plugins", async () => {
    const calls = mockFetch((url) => {
      if (url.includes("/api/v1/plugins/catalog")) return jsonResponse([]);
      if (url.endsWith("/api/v1/plugins/installed")) return jsonResponse([]);
      if (url.includes("/api/v1/plugins/installed/")) {
        return jsonResponse({ plugin_id: "text-toolkit" });
      }
      if (url.endsWith("/api/v1/plugins/install")) {
        return jsonResponse({ plugin_id: "text-toolkit" });
      }
      if (url.endsWith("/enable") || url.endsWith("/disable")) {
        return jsonResponse({ plugin_id: "text-toolkit" });
      }
      if (url.endsWith("/api/v1/plugins/text-toolkit")) {
        return jsonResponse({ message: "Plugin desinstalado" });
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const client = new ApiClient({ baseUrl: "http://api", token: "tok" });
    await client.listPluginsCatalog({
      query: "text toolkit",
      capability: "tools:register",
    });
    await client.listPluginsCatalog();
    await client.listInstalledPlugins();
    await client.getInstalledPlugin("a/b");
    await client.installPlugin({
      plugin_id: "text-toolkit",
      version: "1.0.0",
      enable: true,
    });
    await client.enablePlugin("text-toolkit");
    await client.disablePlugin("text-toolkit");
    const removed = await client.uninstallPlugin("text-toolkit");

    expect(removed.message).toBe("Plugin desinstalado");
    expect(calls[0].url).toBe(
      "http://api/api/v1/plugins/catalog?query=text+toolkit&capability=tools%3Aregister",
    );
    expect(calls[1].url).toBe("http://api/api/v1/plugins/catalog");
    expect(calls[2].url).toBe("http://api/api/v1/plugins/installed");
    expect(calls[3].url).toBe(
      "http://api/api/v1/plugins/installed/a%2Fb",
    );
    expect(calls[4].init.method).toBe("POST");
    expect(JSON.parse(String(calls[4].init.body))).toEqual({
      plugin_id: "text-toolkit",
      version: "1.0.0",
      enable: true,
    });
    expect(calls[5].init.method).toBe("POST");
    expect(calls[5].url).toBe("http://api/api/v1/plugins/text-toolkit/enable");
    expect(calls[6].init.method).toBe("POST");
    expect(calls[6].url).toBe("http://api/api/v1/plugins/text-toolkit/disable");
    expect(calls[7].init.method).toBe("DELETE");
    expect(calls[7].url).toBe("http://api/api/v1/plugins/text-toolkit");
    expect(header(calls[7].init, "Authorization")).toBe("Bearer tok");
  });

  it("expõe CRUD, validação, execução e histórico de workflows", async () => {
    const calls = mockFetch((url, init) => {
      if (url.endsWith("/api/v1/workflows/validate")) {
        return jsonResponse({ valid: true, errors: [], warnings: [] });
      }
      if (url.endsWith("/api/v1/workflows") && init.method === "POST") {
        return jsonResponse({ id: "wf-1" });
      }
      if (url.endsWith("/api/v1/workflows")) return jsonResponse([]);
      if (url.endsWith("/api/v1/workflows/wf%2F1/runs")) return jsonResponse([]);
      if (url.endsWith("/api/v1/workflows/wf%2F1/run")) {
        return jsonResponse({ id: "run-1", status: "completed" });
      }
      if (url.endsWith("/api/v1/workflows/wf%2F1")) {
        if (init.method === "PUT") return jsonResponse({ id: "wf/1" });
        if (init.method === "DELETE") {
          return jsonResponse({ message: "Workflow removido" });
        }
        return jsonResponse({ id: "wf/1" });
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const client = new ApiClient({ baseUrl: "http://api", token: "tok" });
    await client.listWorkflows();
    await client.validateWorkflow({ name: "Fluxo", description: "", steps: [] });
    await client.createWorkflow({ name: "Fluxo", description: "", steps: [] });
    await client.getWorkflow("wf/1");
    await client.updateWorkflow("wf/1", {
      name: "Fluxo 2",
      description: "",
      steps: [],
    });
    await client.deleteWorkflow("wf/1");
    const run = await client.runWorkflow("wf/1");
    await client.listWorkflowRuns("wf/1");

    expect(run.id).toBe("run-1");
    expect(calls[0].url).toBe("http://api/api/v1/workflows");
    expect(calls[1].url).toBe("http://api/api/v1/workflows/validate");
    expect(calls[1].init.method).toBe("POST");
    expect(JSON.parse(String(calls[1].init.body))).toEqual({
      name: "Fluxo",
      description: "",
      steps: [],
    });
    expect(calls[2].init.method).toBe("POST");
    expect(calls[3].url).toBe("http://api/api/v1/workflows/wf%2F1");
    expect(calls[4].init.method).toBe("PUT");
    expect(JSON.parse(String(calls[4].init.body))).toEqual({
      name: "Fluxo 2",
      description: "",
      steps: [],
    });
    expect(calls[5].init.method).toBe("DELETE");
    expect(calls[6].url).toBe("http://api/api/v1/workflows/wf%2F1/run");
    expect(calls[6].init.method).toBe("POST");
    expect(calls[7].url).toBe("http://api/api/v1/workflows/wf%2F1/runs");
  });

  it("expõe endpoints do scheduler", async () => {
    const calls = mockFetch((url, init) => {
      if (url.endsWith("/api/v1/scheduler/jobs") && init.method === "POST") {
        return jsonResponse({ id: "job-1" });
      }
      if (url.endsWith("/api/v1/scheduler/jobs")) return jsonResponse([]);
      if (url.endsWith("/api/v1/scheduler/jobs/job-1/runs")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/v1/scheduler/jobs/job-1/run")) {
        return jsonResponse({ id: "srun-1", status: "success" });
      }
      if (url.endsWith("/api/v1/scheduler/jobs/job-1")) {
        if (init.method === "PATCH") return jsonResponse({ id: "job-1" });
        if (init.method === "DELETE") {
          return jsonResponse({ message: "Job removido" });
        }
        return jsonResponse({ id: "job-1" });
      }
      if (url.endsWith("/api/v1/scheduler/health")) {
        return jsonResponse({ running: true });
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const client = new ApiClient({ baseUrl: "http://api", token: "tok" });
    await client.listSchedulerJobs();
    await client.createSchedulerJob({
      name: "Job",
      job_type: "workflow",
      workflow_id: "wf-1",
      schedule_kind: "interval",
      cron_expression: "",
      interval_seconds: 60,
      run_at: "",
      enabled: true,
    });
    await client.getSchedulerJob("job-1");
    await client.updateSchedulerJob("job-1", { enabled: false });
    await client.deleteSchedulerJob("job-1");
    const run = await client.runSchedulerJobNow("job-1");
    await client.listSchedulerJobRuns("job-1");
    await client.getSchedulerHealth();

    expect(run.id).toBe("srun-1");
    expect(calls[0].url).toBe("http://api/api/v1/scheduler/jobs");
    expect(calls[1].init.method).toBe("POST");
    expect(JSON.parse(String(calls[1].init.body))).toEqual({
      name: "Job",
      job_type: "workflow",
      workflow_id: "wf-1",
      schedule_kind: "interval",
      cron_expression: "",
      interval_seconds: 60,
      run_at: "",
      enabled: true,
    });
    expect(calls[3].init.method).toBe("PATCH");
    expect(JSON.parse(String(calls[3].init.body))).toEqual({
      enabled: false,
    });
    expect(calls[4].init.method).toBe("DELETE");
    expect(calls[5].init.method).toBe("POST");
    expect(calls[5].url).toBe("http://api/api/v1/scheduler/jobs/job-1/run");
    expect(calls[6].url).toBe("http://api/api/v1/scheduler/jobs/job-1/runs");
    expect(calls[7].url).toBe("http://api/api/v1/scheduler/health");
  });

  it("expõe endpoints de observabilidade com filtros de query", async () => {
    const calls = mockFetch((url) => {
      if (url.endsWith("/api/v1/observability/summary")) {
        return jsonResponse({ enabled: true });
      }
      if (url.includes("/api/v1/observability/traces/trace%2F1")) {
        return jsonResponse({ trace_id: "trace/1", spans: [], count: 0 });
      }
      if (url.includes("/api/v1/observability/traces")) {
        return jsonResponse({ spans: [], count: 0 });
      }
      if (url.endsWith("/api/v1/observability/metrics")) {
        return jsonResponse({ metrics: [], count: 0 });
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const client = new ApiClient({ baseUrl: "http://api", token: "tok" });
    await client.getObservabilitySummary();
    await client.listObservabilityTraces({
      trace_id: "abc",
      name: "GET /health",
      status: "ok",
      limit: 10,
    });
    await client.listObservabilityTraces();
    await client.getObservabilityTrace("trace/1");
    await client.getObservabilityMetrics();

    expect(calls[0].url).toBe("http://api/api/v1/observability/summary");
    expect(calls[1].url).toBe(
      "http://api/api/v1/observability/traces?trace_id=abc&name=GET+%2Fhealth&status=ok&limit=10",
    );
    expect(calls[2].url).toBe("http://api/api/v1/observability/traces");
    expect(calls[3].url).toBe(
      "http://api/api/v1/observability/traces/trace%2F1",
    );
    expect(calls[4].url).toBe("http://api/api/v1/observability/metrics");
  });
});
