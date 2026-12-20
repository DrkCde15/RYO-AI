import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { jsonResponse, type FakeResponse } from "./test/http";

const USER_INFO = {
  username: "desktop",
  active: true,
  roles: ["admin"],
  permissions: [],
};

const WORKFLOW = {
  id: "wf-1",
  username: "desktop",
  name: "Fluxo",
  description: "",
  steps: [],
  version: 1,
  created_at: "",
  updated_at: "",
};

function installTauri() {
  const invoke = vi.fn(async (command: string) => {
    if (command === "backend_info") {
      return { base_url: "http://127.0.0.1:4321", token: "desktop-token" };
    }
    throw new Error(`comando inesperado: ${command}`);
  });
  (window as unknown as { __TAURI__?: unknown }).__TAURI__ = {
    core: { invoke },
  };
  return invoke;
}

function stubFetch(
  handler: (url: string, init: RequestInit) => FakeResponse | Promise<FakeResponse>,
) {
  const requests: Array<{ url: string; init: RequestInit }> = [];
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const requestInit = init ?? {};
    requests.push({ url, init: requestInit });
    return (await handler(url, requestInit)) as unknown as Response;
  });
  vi.stubGlobal("fetch", mock);
  return { mock, requests };
}

describe("App navegação Fase 4", () => {
  it("navega entre Conversa, Marketplace, Workflows, Agendador e Observabilidade", async () => {
    installTauri();
    const { requests } = stubFetch((url) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      if (url.includes("/api/v1/plugins/catalog")) {
        return jsonResponse([
          {
            id: "text-toolkit",
            name: "Text Toolkit",
            version: "1.0.0",
            description: "Ferramentas de texto",
            author: "RYO",
            license: "MIT",
            homepage: "",
            tags: [],
            capabilities: ["tools:register"],
            permissions: [],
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
          },
        ]);
      }
      if (url.endsWith("/api/v1/plugins/installed")) return jsonResponse([]);
      if (url.endsWith("/api/v1/workflows")) return jsonResponse([WORKFLOW]);
      if (url.endsWith("/api/v1/workflows/wf-1/runs")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/v1/scheduler/jobs")) return jsonResponse([]);
      if (url.endsWith("/api/v1/scheduler/health")) {
        return jsonResponse({
          running: true,
          jobs: 0,
          active_jobs: 0,
          running_jobs: 0,
          max_workers: 2,
          poll_interval_seconds: 1,
        });
      }
      if (url.endsWith("/api/v1/observability/summary")) {
        return jsonResponse({
          enabled: true,
          service_name: "ryo-api",
          spans_buffered: 0,
          metrics_series: 0,
          exporters: "memory",
        });
      }
      if (url.includes("/api/v1/observability/traces")) {
        return jsonResponse({ spans: [], count: 0 });
      }
      if (url.endsWith("/api/v1/observability/metrics")) {
        return jsonResponse({ metrics: [], count: 0 });
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );

    for (const name of [
      "Conversa",
      "Workflows",
      "Marketplace",
      "Agendador",
      "Observabilidade",
    ]) {
      expect(screen.getByRole("button", { name })).toBeInTheDocument();
    }
    expect(screen.getByRole("button", { name: "Chat" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Agente" })).toBeInTheDocument();
    expect(screen.getByLabelText("Mensagem")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Marketplace" }));
    await screen.findByRole("heading", { name: "Marketplace de plugins" });
    await screen.findByText("Text Toolkit");
    expect(screen.queryByRole("button", { name: "Chat" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Agente" })).toBeNull();
    expect(screen.queryByLabelText("Mensagem")).toBeNull();
    expect(screen.getByRole("button", { name: "Marketplace" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    await user.click(screen.getByRole("button", { name: "Workflows" }));
    await screen.findByRole("heading", { name: "Workflow Builder" });
    await screen.findByText("Fluxo");

    await user.click(screen.getByRole("button", { name: "Agendador" }));
    await screen.findByRole("heading", { name: "Agendador" });
    await waitFor(() =>
      expect(screen.getByTestId("scheduler-health")).toHaveTextContent(
        "Agendador ativo",
      ),
    );

    await user.click(
      screen.getByRole("button", { name: "Observabilidade" }),
    );
    await screen.findByRole("heading", { name: "Observabilidade" });
    await screen.findByText(/Serviço: ryo-api/);

    await user.click(screen.getByRole("button", { name: "Conversa" }));
    expect(screen.getByRole("button", { name: "Chat" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Agente" })).toBeInTheDocument();
    expect(screen.getByLabelText("Mensagem")).toBeInTheDocument();
    expect(
      requests.some((request) =>
        request.url.includes("/api/v1/plugins/catalog"),
      ),
    ).toBe(true);
  });
});
