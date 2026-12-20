import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { jsonResponse, type FakeResponse } from "../test/http";
import { MarketplaceView } from "./MarketplaceView";
import { ObservabilityView } from "./ObservabilityView";
import { SchedulerView } from "./SchedulerView";
import { WorkflowBuilderView } from "./WorkflowBuilderView";

interface RecordedRequest {
  url: string;
  init: RequestInit;
}

function stubFetch(
  handler: (
    url: string,
    init: RequestInit,
  ) => FakeResponse | Promise<FakeResponse>,
) {
  const requests: RecordedRequest[] = [];
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const requestInit = init ?? {};
    requests.push({ url, init: requestInit });
    return (await handler(url, requestInit)) as unknown as Response;
  });
  vi.stubGlobal("fetch", mock);
  return { mock, requests };
}

function bodyOf(init: RequestInit): unknown {
  return JSON.parse(String(init.body));
}

function makeClient() {
  return new ApiClient({ baseUrl: "http://api", token: "tok" });
}

function catalogEntry(overrides: Record<string, unknown> = {}) {
  return {
    id: "text-toolkit",
    name: "Text Toolkit",
    version: "1.0.0",
    description: "Ferramentas de texto",
    author: "RYO",
    license: "MIT",
    homepage: "",
    tags: ["texto"],
    capabilities: ["tools:register"],
    permissions: ["tools:list"],
    entrypoint: "plugin.py",
    min_platform_version: "3.0.0",
    max_platform_version: null,
    digest: "sha256:abc",
    source: "builtin",
    compatible: true,
    installed: false,
    enabled: false,
    status: "",
    installed_version: "",
    ...overrides,
  };
}

function installation(overrides: Record<string, unknown> = {}) {
  return {
    plugin_id: "text-toolkit",
    name: "Text Toolkit",
    version: "1.0.0",
    description: "Ferramentas de texto",
    author: "RYO",
    tags: ["texto"],
    capabilities: ["tools:register"],
    permissions: ["tools:list"],
    status: "active",
    enabled: true,
    active: true,
    digest: "sha256:abc",
    error: "",
    installed_by: "desktop",
    installed_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    tools: ["plugin.text-toolkit.word_count"],
    ...overrides,
  };
}

describe("MarketplaceView", () => {
  it("lista catálogo, busca com filtros e gerencia ciclo de vida", async () => {
    let installedList: ReturnType<typeof installation>[] = [];
    let catalogInstalled = false;

    const { requests } = stubFetch((url, init) => {
      if (url.includes("/api/v1/plugins/catalog")) {
        return jsonResponse([
          catalogEntry({
            installed: catalogInstalled,
            enabled: catalogInstalled,
            status: catalogInstalled ? "active" : "",
            installed_version: catalogInstalled ? "1.0.0" : "",
          }),
          catalogEntry({
            id: "incompat",
            name: "Incompatível",
            version: "0.1.0",
            compatible: false,
            digest: "sha256:def",
          }),
        ]);
      }
      if (url.endsWith("/api/v1/plugins/installed")) {
        return jsonResponse(installedList);
      }
      if (url.endsWith("/api/v1/plugins/install") && init.method === "POST") {
        installedList = [installation()];
        catalogInstalled = true;
        return jsonResponse(installedList[0]);
      }
      if (url.endsWith("/api/v1/plugins/text-toolkit/disable")) {
        installedList = [
          installation({
            status: "disabled",
            enabled: false,
            active: false,
            tools: [],
          }),
        ];
        return jsonResponse(installedList[0]);
      }
      if (url.endsWith("/api/v1/plugins/text-toolkit/enable")) {
        installedList = [installation()];
        return jsonResponse(installedList[0]);
      }
      if (
        url.endsWith("/api/v1/plugins/text-toolkit") &&
        init.method === "DELETE"
      ) {
        installedList = [];
        catalogInstalled = false;
        return jsonResponse({ message: "Plugin desinstalado" });
      }
      throw new Error(`URL inesperada: ${url} ${init.method}`);
    });

    const user = userEvent.setup();
    render(<MarketplaceView client={makeClient()} />);

    const catalogCard = (
      await screen.findByText("Text Toolkit")
    ).closest("li") as HTMLElement;
    expect(
      within(catalogCard).getByText("Ferramentas de texto"),
    ).toBeInTheDocument();

    const incompatibleCard = screen
      .getByText("Incompatível")
      .closest("li") as HTMLElement;
    expect(
      within(incompatibleCard).getByRole("button", { name: "Instalar" }),
    ).toBeDisabled();

    await user.click(
      within(catalogCard).getByRole("button", { name: "Instalar" }),
    );

    await screen.findByText("Plugin text-toolkit instalado.");
    const installRequest = requests.find(
      (request) =>
        request.url.endsWith("/api/v1/plugins/install") &&
        request.init.method === "POST",
    );
    expect(bodyOf(installRequest!.init)).toEqual({
      plugin_id: "text-toolkit",
      version: "1.0.0",
      enable: true,
    });

    const installedSection = screen.getByRole("region", {
      name: "Plugins instalados",
    });
    await within(installedSection).findByText("Text Toolkit");
    expect(
      within(installedSection).getByText(
        /Ferramentas: plugin\.text-toolkit\.word_count/,
      ),
    ).toBeInTheDocument();

    await user.click(
      within(installedSection).getByRole("button", { name: "Desativar" }),
    );
    await screen.findByText("Plugin text-toolkit desativado.");
    await within(installedSection).findByRole("button", { name: "Ativar" });

    await user.click(
      within(installedSection).getByRole("button", { name: "Ativar" }),
    );
    await screen.findByText("Plugin text-toolkit ativado.");
    await within(installedSection).findByRole("button", { name: "Desativar" });

    await user.click(
      within(installedSection).getByRole("button", { name: "Desinstalar" }),
    );
    await screen.findByText("Plugin text-toolkit desinstalado.");
    expect(
      within(installedSection).getByText("Nenhum plugin instalado."),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText("Buscar plugins"), "texto");
    await user.selectOptions(screen.getByLabelText("Capacidade"), "tools:register");
    await user.click(screen.getByRole("button", { name: "Buscar" }));
    await waitFor(() =>
      expect(
        requests.some((request) =>
          request.url.includes(
            "/api/v1/plugins/catalog?query=texto&capability=tools%3Aregister",
          ),
        ),
      ).toBe(true),
    );
  });

  it("exibe erro da API e estado sem conexão", async () => {
    stubFetch((url) => {
      if (url.includes("/api/v1/plugins/catalog")) {
        return jsonResponse([catalogEntry()]);
      }
      if (url.endsWith("/api/v1/plugins/installed")) return jsonResponse([]);
      if (url.endsWith("/api/v1/plugins/install")) {
        return jsonResponse(
          { detail: "Plugin desabilitado para execução de código" },
          503,
          "Service Unavailable",
        );
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    const { unmount } = render(<MarketplaceView client={makeClient()} />);
    const card = (await screen.findByText("Text Toolkit")).closest(
      "li",
    ) as HTMLElement;
    await user.click(within(card).getByRole("button", { name: "Instalar" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Plugin desabilitado para execução de código",
      ),
    );
    unmount();

    render(<MarketplaceView client={null} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "não conectado ao backend",
    );
  });
});

describe("WorkflowBuilderView", () => {
  const createdWorkflow = (
    body: {
      name: string;
      description: string;
      steps: Array<Record<string, unknown>>;
    },
    version = 1,
  ) => ({
    id: "wf-1",
    username: "desktop",
    name: body.name,
    description: body.description,
    steps: body.steps,
    version,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  });

  const completedRun = {
    id: "run-1",
    workflow_id: "wf-1",
    username: "desktop",
    status: "completed",
    started_at: "2026-01-01T00:00:00Z",
    finished_at: "2026-01-01T00:00:01Z",
    duration_ms: 12,
    steps: [
      {
        id: "passo-1",
        name: "Contar",
        step_type: "tool",
        tool_name: "echo",
        status: "completed",
        result: "ok",
        error: "",
      },
    ],
    context: {},
    error: "",
  };

  it("monta, conecta, arrasta, valida, salva e executa workflow", async () => {
    let savedWorkflow: Record<string, unknown> | null = null;
    let runHistory: Array<Record<string, unknown>> = [];

    const { requests } = stubFetch((url, init) => {
      if (url.endsWith("/api/v1/workflows") && init.method === "POST") {
        savedWorkflow = createdWorkflow(bodyOf(init) as never);
        return jsonResponse(savedWorkflow);
      }
      if (url.endsWith("/api/v1/workflows")) {
        return jsonResponse(savedWorkflow ? [savedWorkflow] : []);
      }
      if (url.endsWith("/api/v1/workflows/validate")) {
        return jsonResponse({ valid: true, errors: [], warnings: [] });
      }
      if (url.endsWith("/api/v1/workflows/wf-1/run")) {
        runHistory = [completedRun];
        return jsonResponse(completedRun);
      }
      if (url.endsWith("/api/v1/workflows/wf-1/runs")) {
        return jsonResponse(runHistory);
      }
      throw new Error(`URL inesperada: ${url} ${init.method}`);
    });

    const user = userEvent.setup();
    render(<WorkflowBuilderView client={makeClient()} />);

    await screen.findByText("Nenhum workflow salvo.");
    await user.type(screen.getByLabelText("Nome do workflow"), "Meu fluxo");
    await user.click(screen.getByRole("button", { name: "Adicionar passo" }));

    const firstNode = await screen.findByTestId("workflow-node-passo-1");
    expect(firstNode).toHaveTextContent("Passo 1");

    await user.clear(screen.getByLabelText("Nome do passo"));
    await user.type(screen.getByLabelText("Nome do passo"), "Contar");
    await user.type(screen.getByLabelText("Ferramenta"), "echo");
    const argsField = screen.getByLabelText("Argumentos (JSON)");
    fireEvent.change(argsField, { target: { value: '{"text":"Olá"}' } });

    await user.click(screen.getByRole("button", { name: "Adicionar passo" }));
    await screen.findByTestId("workflow-node-passo-2");
    await user.type(screen.getByLabelText("Ferramenta"), "slugify");
    await user.selectOptions(screen.getByLabelText("Tipo do passo"), "ai_complete");
    await user.click(screen.getByRole("checkbox", { name: "Depende de passo-1" }));

    expect(
      document.querySelector('[data-edge="passo-1->passo-2"]'),
    ).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByTestId("workflow-node-passo-1"), {
      button: 0,
      clientX: 100,
      clientY: 100,
    });
    fireEvent.pointerMove(window, { clientX: 250, clientY: 180 });
    fireEvent.pointerUp(window);
    await waitFor(() => {
      const node = screen.getByTestId("workflow-node-passo-1");
      expect(node).toHaveStyle({ left: "190px", top: "120px" });
    });
    expect(screen.getByLabelText("ID do passo")).toHaveValue("passo-1");

    await user.click(screen.getByRole("button", { name: "Validar" }));
    await screen.findByText("Workflow válido.");
    const validateRequest = requests.find((request) =>
      request.url.endsWith("/api/v1/workflows/validate"),
    );
    const validateBody = bodyOf(validateRequest!.init) as {
      name: string;
      description: string;
      steps: Array<Record<string, unknown>>;
    };
    expect(validateBody.name).toBe("Meu fluxo");
    expect(validateBody.steps).toHaveLength(2);
    expect(validateBody.steps[0]).toMatchObject({
      id: "passo-1",
      name: "Contar",
      step_type: "tool",
      tool_name: "echo",
      args: { text: "Olá" },
      depends_on: [],
      position: { x: 190, y: 120 },
    });
    expect(validateBody.steps[1]).toMatchObject({
      id: "passo-2",
      name: "Passo 2",
      step_type: "ai_complete",
      tool_name: "slugify",
      depends_on: ["passo-1"],
      position: { x: 270, y: 40 },
    });

    await user.click(screen.getByRole("button", { name: "Salvar" }));
    await screen.findByText("Workflow salvo (v1).");
    const createRequest = requests.find(
      (request) =>
        request.url.endsWith("/api/v1/workflows") &&
        request.init.method === "POST",
    );
    expect(bodyOf(createRequest!.init)).toEqual(validateBody);

    await user.click(screen.getByRole("button", { name: "Executar" }));
    await screen.findByText("Execução run-1 · completed");
    await screen.findByText("Execução completed.");
    expect(screen.getByText("ok")).toBeInTheDocument();

    const history = screen.getByRole("region", {
      name: "Histórico de execuções",
    });
    expect(within(history).getByText(/run-1/)).toBeInTheDocument();
    expect(within(history).getByText(/12 ms/)).toBeInTheDocument();
  });

  it("valida JSON inválido, atualiza workflow existente e exclui", async () => {
    const existing = {
      id: "wf-1",
      username: "desktop",
      name: "Fluxo existente",
      description: "desc",
      version: 1,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
      steps: [
        {
          id: "a",
          name: "Passo A",
          step_type: "tool",
          tool_name: "echo",
          args: { x: 1 },
          depends_on: [],
          condition: "",
          max_retries: 0,
          timeout: 60,
          position: { x: 40, y: 40 },
        },
        {
          id: "b",
          name: "Passo B",
          step_type: "tool",
          tool_name: "echo",
          args: {},
          depends_on: ["a"],
          condition: "",
          max_retries: 0,
          timeout: 60,
          position: { x: 300, y: 40 },
        },
      ],
    };
    let current = existing;
    const previousRun = {
      id: "run-old",
      workflow_id: "wf-1",
      username: "desktop",
      status: "failed",
      started_at: "2026-01-01T00:00:00Z",
      finished_at: "2026-01-01T00:00:01Z",
      duration_ms: 5,
      steps: [],
      context: {},
      error: "falhou",
    };

    const { requests } = stubFetch((url, init) => {
      if (url.endsWith("/api/v1/workflows/wf-1") && init.method === "PUT") {
        const body = bodyOf(init) as typeof existing;
        current = { ...existing, ...body, version: 2 };
        return jsonResponse(current);
      }
      if (url.endsWith("/api/v1/workflows/wf-1") && init.method === "DELETE") {
        return jsonResponse({ message: "Workflow removido" });
      }
      if (url.endsWith("/api/v1/workflows/wf-1/runs")) {
        return jsonResponse([previousRun]);
      }
      if (url.endsWith("/api/v1/workflows")) {
        return jsonResponse([current]);
      }
      throw new Error(`URL inesperada: ${url} ${init.method}`);
    });

    const user = userEvent.setup();
    render(<WorkflowBuilderView client={makeClient()} />);

    await screen.findByTestId("workflow-node-a");
    await screen.findByTestId("workflow-node-b");
    expect(document.querySelector('[data-edge="a->b"]')).toBeInTheDocument();
    const history = screen.getByRole("region", {
      name: "Histórico de execuções",
    });
    expect(within(history).getByText(/run-old/)).toBeInTheDocument();

    const argsField = screen.getByLabelText("Argumentos (JSON)");
    fireEvent.change(argsField, { target: { value: "{" } });
    expect(screen.getByText("JSON inválido.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Salvar" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Corrija os argumentos JSON antes de salvar.",
      ),
    );
    expect(
      requests.some((request) => request.init.method === "PUT"),
    ).toBe(false);

    fireEvent.change(argsField, { target: { value: '{"x":2}' } });
    await user.clear(screen.getByLabelText("Nome do workflow"));
    await user.type(screen.getByLabelText("Nome do workflow"), "Fluxo v2");
    await user.click(screen.getByRole("button", { name: "Salvar" }));
    await screen.findByText("Workflow salvo (v2).");
    const updateRequest = requests.find(
      (request) => request.init.method === "PUT",
    );
    expect(updateRequest?.url).toBe("http://api/api/v1/workflows/wf-1");
    expect(bodyOf(updateRequest!.init)).toMatchObject({
      name: "Fluxo v2",
      description: "desc",
    });

    // Renomear id atualiza dependências (passo b depende de a -> b depende de renomeado).
    await user.clear(screen.getByLabelText("ID do passo"));
    await user.type(screen.getByLabelText("ID do passo"), "renomeado");
    expect(
      document.querySelector('[data-edge="renomeado->b"]'),
    ).toBeInTheDocument();

    // Remover passo selecionado.
    await user.click(screen.getByRole("button", { name: "Remover passo" }));
    expect(screen.queryByTestId("workflow-node-renomeado")).toBeNull();
    expect(screen.getByTestId("workflow-node-b")).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Excluir workflow" }),
    );
    await screen.findByText("Workflow removido.");
    const deleteRequest = requests.find(
      (request) => request.init.method === "DELETE",
    );
    expect(deleteRequest?.url).toBe("http://api/api/v1/workflows/wf-1");
    expect(screen.getByText("Nenhum workflow salvo.")).toBeInTheDocument();
  });
});

describe("SchedulerView", () => {
  const workflow = {
    id: "wf-1",
    username: "desktop",
    name: "Fluxo agendado",
    description: "",
    steps: [],
    version: 1,
    created_at: "",
    updated_at: "",
  };

  function makeJob(
    body: Record<string, unknown>,
    overrides: Record<string, unknown> = {},
  ) {
    return {
      id: "job-1",
      name: String(body.name ?? "Job"),
      username: "desktop",
      job_type: "workflow",
      payload: { workflow_id: body.workflow_id },
      schedule_kind: String(body.schedule_kind ?? "interval"),
      cron_expression: String(body.cron_expression ?? ""),
      interval_seconds: Number(body.interval_seconds ?? 0),
      run_at: String(body.run_at ?? ""),
      enabled: body.enabled !== false,
      status: body.enabled === false ? "disabled" : "active",
      next_run_at: "2026-01-01T00:01:00Z",
      last_run_at: "",
      last_status: "",
      last_error: "",
      run_count: 0,
      failure_count: 0,
      created_at: "",
      updated_at: "",
      ...overrides,
    };
  }

  it("cria job, executa agora, alterna estado, mostra execuções e remove", async () => {
    let jobs: Array<Record<string, unknown>> = [];
    let runs: Array<Record<string, unknown>> = [];

    const { requests } = stubFetch((url, init) => {
      if (url.endsWith("/api/v1/workflows")) return jsonResponse([workflow]);
      if (url.endsWith("/api/v1/scheduler/jobs") && init.method === "POST") {
        const body = bodyOf(init) as Record<string, unknown>;
        const job = makeJob(body);
        jobs = [job];
        return jsonResponse(job);
      }
      if (url.endsWith("/api/v1/scheduler/jobs")) return jsonResponse(jobs);
      if (url.endsWith("/api/v1/scheduler/health")) {
        return jsonResponse({
          running: true,
          jobs: jobs.length,
          active_jobs: jobs.filter((job) => job.status === "active").length,
          running_jobs: 0,
          max_workers: 2,
          poll_interval_seconds: 0.5,
        });
      }
      if (url.endsWith("/api/v1/scheduler/jobs/job-1/run")) {
        const run = {
          id: "srun-1",
          job_id: "job-1",
          username: "desktop",
          status: "success",
          scheduled_for: "2026-01-01T00:01:00Z",
          started_at: "2026-01-01T00:01:00Z",
          finished_at: "2026-01-01T00:01:00Z",
          duration_ms: 5,
          result: '{"status":"completed"}',
          error: "",
        };
        runs = [run];
        jobs = [
          makeJob(jobs[0], {
            status: "active",
            run_count: 1,
            last_status: "success",
            last_run_at: run.started_at,
          }),
        ];
        return jsonResponse(run);
      }
      if (url.endsWith("/api/v1/scheduler/jobs/job-1/runs")) {
        return jsonResponse(runs);
      }
      if (url.endsWith("/api/v1/scheduler/jobs/job-1") && init.method === "PATCH") {
        const body = bodyOf(init) as Record<string, unknown>;
        const enabled = body.enabled === true;
        jobs = [
          makeJob(jobs[0], {
            enabled,
            status: enabled ? "active" : "disabled",
          }),
        ];
        return jsonResponse(jobs[0]);
      }
      if (url.endsWith("/api/v1/scheduler/jobs/job-1") && init.method === "DELETE") {
        jobs = [];
        return jsonResponse({ message: "Job removido" });
      }
      throw new Error(`URL inesperada: ${url} ${init.method}`);
    });

    const user = userEvent.setup();
    render(<SchedulerView client={makeClient()} />);

    await screen.findByText("Nenhum job agendado.");
    const health = screen.getByTestId("scheduler-health");
    expect(health).toHaveTextContent("Agendador ativo");
    await waitFor(() =>
      expect(screen.getByLabelText("Workflow")).toHaveValue("wf-1"),
    );

    await user.type(screen.getByLabelText("Nome do job"), "Backup diário");
    await user.click(screen.getByRole("button", { name: "Criar job" }));
    await screen.findByText('Job "Backup diário" criado.');

    const createRequest = requests.find(
      (request) =>
        request.url.endsWith("/api/v1/scheduler/jobs") &&
        request.init.method === "POST",
    );
    expect(bodyOf(createRequest!.init)).toEqual({
      name: "Backup diário",
      job_type: "workflow",
      workflow_id: "wf-1",
      schedule_kind: "interval",
      cron_expression: "",
      interval_seconds: 60,
      run_at: "",
      enabled: true,
    });
    await waitFor(() =>
      expect(screen.getByTestId("scheduler-health")).toHaveTextContent(
        "Jobs: 1",
      ),
    );

    const jobCard = screen.getByTestId("scheduler-job-job-1");
    expect(jobCard).toHaveTextContent("A cada 60s");
    await user.click(
      within(jobCard).getByRole("button", { name: "Executar agora" }),
    );
    await screen.findByText("Job executado: success.");
    const runRequest = requests.find((request) =>
      request.url.endsWith("/api/v1/scheduler/jobs/job-1/run"),
    );
    expect(runRequest?.init.method).toBe("POST");
    const runsSection = screen.getByRole("region", {
      name: "Execuções do job",
    });
    expect(await within(runsSection).findByText(/srun-1/)).toBeInTheDocument();
    expect(within(runsSection).getByText(/success/)).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByTestId("scheduler-job-job-1")).toHaveTextContent(
        "último status: success",
      ),
    );

    await user.click(
      within(screen.getByTestId("scheduler-job-job-1")).getByRole("button", {
        name: "Desativar",
      }),
    );
    await screen.findByText('Job "Backup diário" desativado.');
    const patchRequest = requests.find(
      (request) => request.init.method === "PATCH",
    );
    expect(bodyOf(patchRequest!.init)).toEqual({ enabled: false });
    await within(screen.getByTestId("scheduler-job-job-1")).findByRole(
      "button",
      { name: "Ativar" },
    );

    await user.click(
      within(screen.getByTestId("scheduler-job-job-1")).getByRole("button", {
        name: "Ativar",
      }),
    );
    await screen.findByText('Job "Backup diário" ativado.');
    await within(screen.getByTestId("scheduler-job-job-1")).findByRole(
      "button",
      { name: "Desativar" },
    );

    await user.click(
      within(screen.getByTestId("scheduler-job-job-1")).getByRole("button", {
        name: "Ver execuções",
      }),
    );
    await waitFor(() =>
      expect(
        requests.filter((request) =>
          request.url.endsWith("/api/v1/scheduler/jobs/job-1/runs"),
        ).length,
      ).toBeGreaterThanOrEqual(2),
    );

    await user.click(
      within(screen.getByTestId("scheduler-job-job-1")).getByRole("button", {
        name: "Remover",
      }),
    );
    await screen.findByText("Job removido.");
    const deleteRequest = requests.find(
      (request) => request.init.method === "DELETE",
    );
    expect(deleteRequest?.url).toBe(
      "http://api/api/v1/scheduler/jobs/job-1",
    );
    expect(screen.getByText("Nenhum job agendado.")).toBeInTheDocument();
  });

  it("envia agenda cron e uma vez conforme seleção", async () => {
    const { requests } = stubFetch((url, init) => {
      if (url.endsWith("/api/v1/workflows")) return jsonResponse([workflow]);
      if (url.endsWith("/api/v1/scheduler/jobs") && init.method === "POST") {
        const body = bodyOf(init) as Record<string, unknown>;
        return jsonResponse(makeJob(body, { id: "job-cron" }));
      }
      if (url.endsWith("/api/v1/scheduler/jobs")) return jsonResponse([]);
      if (url.endsWith("/api/v1/scheduler/health")) {
        return jsonResponse({
          running: false,
          jobs: 0,
          active_jobs: 0,
          running_jobs: 0,
          max_workers: 1,
          poll_interval_seconds: 1,
        });
      }
      throw new Error(`URL inesperada: ${url} ${init.method}`);
    });

    const user = userEvent.setup();
    render(<SchedulerView client={makeClient()} />);
    await waitFor(() =>
      expect(screen.getByLabelText("Workflow")).toHaveValue("wf-1"),
    );
    await user.type(screen.getByLabelText("Nome do job"), "Cron job");
    await user.selectOptions(screen.getByLabelText("Agenda"), "cron");
    const cronInput = screen.getByLabelText("Expressão cron");
    expect(cronInput).toHaveValue("*/5 * * * *");
    await user.clear(cronInput);
    await user.type(cronInput, "0 8 * * *");
    await user.click(screen.getByRole("button", { name: "Criar job" }));
    await screen.findByText('Job "Cron job" criado.');
    let createRequest = requests.filter(
      (request) =>
        request.url.endsWith("/api/v1/scheduler/jobs") &&
        request.init.method === "POST",
    )[0];
    expect(bodyOf(createRequest.init)).toMatchObject({
      schedule_kind: "cron",
      cron_expression: "0 8 * * *",
      interval_seconds: 0,
      run_at: "",
    });

    await user.selectOptions(screen.getByLabelText("Agenda"), "once");
    expect(screen.queryByLabelText("Expressão cron")).toBeNull();
    await user.type(screen.getByLabelText("Nome do job"), "Once job");
    await user.type(
      screen.getByLabelText("Executar em (ISO)"),
      "2026-12-31T12:00:00Z",
    );
    await user.click(screen.getByRole("button", { name: "Criar job" }));
    await screen.findByText('Job "Once job" criado.');
    const createRequests = requests.filter(
      (request) =>
        request.url.endsWith("/api/v1/scheduler/jobs") &&
        request.init.method === "POST",
    );
    createRequest = createRequests[1];
    expect(bodyOf(createRequest.init)).toMatchObject({
      name: "Once job",
      schedule_kind: "once",
      cron_expression: "",
      interval_seconds: 0,
      run_at: "2026-12-31T12:00:00Z",
    });
  });
});

describe("ObservabilityView", () => {
  const span = (overrides: Record<string, unknown> = {}) => ({
    trace_id: "trace-1",
    span_id: "span-1",
    parent_span_id: null,
    name: "GET /health",
    kind: "server",
    service_name: "ryo-api",
    status: "ok",
    error: "",
    start_time: "2026-01-01T00:00:00Z",
    end_time: "2026-01-01T00:00:01Z",
    duration_ms: 10,
    attributes: { "http.method": "GET" },
    events: [],
    ...overrides,
  });
  const spans = [
    span(),
    span({ span_id: "span-2", name: "db.query", kind: "client" }),
    span({
      trace_id: "trace-2",
      span_id: "span-3",
      name: "workflow.execute",
      status: "error",
      error: "falhou",
    }),
  ];
  const metrics = [
    {
      name: "http_server_requests_total",
      type: "counter",
      labels: { method: "GET", status: "200" },
      value: 3,
    },
    {
      name: "workers_active",
      type: "gauge",
      labels: {},
      value: 2,
    },
    {
      name: "http_server_request_duration_seconds",
      type: "histogram",
      labels: { status: "200" },
      count: 2,
      sum: 0.5,
      min: 0.1,
      max: 0.4,
      avg: 0.25,
    },
  ];

  it("mostra resumo, traces, detalhes, filtros e métricas", async () => {
    const { requests } = stubFetch((url) => {
      if (url.endsWith("/api/v1/observability/summary")) {
        return jsonResponse({
          enabled: true,
          service_name: "ryo-api",
          spans_buffered: 3,
          metrics_series: 3,
          exporters: "memory",
        });
      }
      if (url.includes("/api/v1/observability/traces/trace-1")) {
        return jsonResponse({
          trace_id: "trace-1",
          spans: spans.slice(0, 2),
          count: 2,
        });
      }
      if (url.includes("/api/v1/observability/traces")) {
        return jsonResponse({ spans, count: spans.length });
      }
      if (url.endsWith("/api/v1/observability/metrics")) {
        return jsonResponse({ metrics, count: metrics.length });
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<ObservabilityView client={makeClient()} />);

    await screen.findByText(/Serviço: ryo-api/);
    const summary = screen.getByTestId("observability-summary");
    expect(summary).toHaveTextContent("Spans em buffer: 3");
    expect(summary).toHaveTextContent("Séries de métricas: 3");
    expect(summary).toHaveTextContent("Exportadores: memory");

    expect(
      screen.getByRole("button", { name: "Abrir trace trace-1" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Abrir trace trace-2" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/GET \/health/).length).toBeGreaterThanOrEqual(1);

    expect(screen.getByText("http_server_requests_total")).toBeInTheDocument();
    expect(screen.getByText("method=GET, status=200")).toBeInTheDocument();
    expect(
      screen.getByText("count=2 sum=0.5 avg=0.25 min=0.1 max=0.4"),
    ).toBeInTheDocument();
    expect(screen.getByText("workers_active")).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Abrir trace trace-1" }),
    );
    const detail = await screen.findByTestId("trace-detail");
    expect(within(detail).getByText(/Trace trace-1/)).toBeInTheDocument();
    expect(within(detail).getByTestId("span-span-1")).toHaveTextContent(
      "GET /health · server · ok · 10 ms",
    );
    expect(
      within(within(detail).getByTestId("span-span-1")).getByText(
        '{"http.method":"GET"}',
      ),
    ).toBeInTheDocument();
    expect(within(detail).getByTestId("span-span-2")).toHaveTextContent(
      "db.query · client · ok · 10 ms",
    );

    await user.type(
      screen.getByLabelText("Filtrar por nome"),
      "workflow.execute",
    );
    await user.selectOptions(screen.getByLabelText("Status"), "error");
    await user.click(screen.getByRole("button", { name: "Filtrar" }));
    await waitFor(() =>
      expect(
        requests.some((request) =>
          request.url.includes(
            "/api/v1/observability/traces?name=workflow.execute&status=error",
          ),
        ),
      ).toBe(true),
    );
    expect(screen.queryByTestId("trace-detail")).toBeNull();

    const before = requests.filter((request) =>
      request.url.endsWith("/api/v1/observability/summary"),
    ).length;
    await user.click(screen.getByRole("button", { name: "Atualizar" }));
    await waitFor(() =>
      expect(
        requests.filter((request) =>
          request.url.endsWith("/api/v1/observability/summary"),
        ).length,
      ).toBeGreaterThan(before),
    );
  });

  it("exibe erro da API e estado sem conexão", async () => {
    stubFetch((url) => {
      if (url.endsWith("/api/v1/observability/summary")) {
        return jsonResponse({ detail: "Observabilidade indisponível" }, 503);
      }
      if (url.includes("/api/v1/observability/traces")) {
        return jsonResponse({ spans: [], count: 0 });
      }
      if (url.endsWith("/api/v1/observability/metrics")) {
        return jsonResponse({ metrics: [], count: 0 });
      }
      throw new Error(`URL inesperada: ${url}`);
    });
    const { unmount } = render(
      <ObservabilityView client={makeClient()} />,
    );
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Observabilidade indisponível",
      ),
    );
    unmount();

    render(<ObservabilityView client={null} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "não conectado ao backend",
    );
  });
});
