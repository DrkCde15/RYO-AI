import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import {
  hangingSseResponse,
  jsonResponse,
  sseResponse,
  type FakeResponse,
} from "./test/http";

type InvokeHandler = (
  command: string,
  args?: Record<string, unknown>,
) => Promise<unknown> | unknown;

function installTauri(handler: InvokeHandler) {
  const invoke = vi.fn(
    async (command: string, args?: Record<string, unknown>) =>
      await handler(command, args),
  );
  (window as unknown as { __TAURI__?: unknown }).__TAURI__ = {
    core: { invoke },
  };
  return invoke;
}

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

function header(init: RequestInit, name: string): string | undefined {
  const headers = init.headers as Record<string, string> | undefined;
  return headers?.[name];
}

function bodyOf(init: RequestInit): unknown {
  return JSON.parse(String(init.body));
}

function tauriBackendInfo(): InvokeHandler {
  return (command) => {
    if (command === "backend_info") {
      return { base_url: "http://127.0.0.1:4321", token: "desktop-token" };
    }
    throw new Error(`comando inesperado: ${command}`);
  };
}

const USER_INFO = {
  username: "desktop",
  active: true,
  roles: ["admin"],
  permissions: [],
};

describe("App", () => {
  it("inicializa via Tauri e conversa em SSE preservando conversa e histórico", async () => {
    const invoke = installTauri(tauriBackendInfo());
    let chatCalls = 0;

    const { requests } = stubFetch((url, init) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      if (url.endsWith("/api/v1/chat/stream")) {
        chatCalls += 1;
        if (chatCalls === 1) {
          return sseResponse([
            ["start", { conversation_id: "conv-1", provider: "groq", model: "llama" }],
            ["token", { text: "Olá" }],
            ["token", { text: " mundo" }],
            ["done", { content: "Olá mundo", conversation_id: "conv-1" }],
          ]);
        }
        return sseResponse([
          ["start", { conversation_id: "conv-1", provider: "groq", model: "llama" }],
          ["token", { text: "Tudo ótimo" }],
          ["done", { content: "Tudo ótimo", conversation_id: "conv-1" }],
        ]);
      }
      throw new Error(`URL inesperada: ${url} method=${init.method}`);
    });

    const user = userEvent.setup();
    render(<App />);

    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );
    expect(invoke).toHaveBeenCalledWith("backend_info");
    expect(screen.getByRole("heading", { name: "Como posso ajudar?" })).toBeInTheDocument();

    const meRequest = requests.find((r) => r.url.endsWith("/api/v1/auth/me"));
    expect(meRequest?.url).toBe("http://127.0.0.1:4321/api/v1/auth/me");
    expect(header(meRequest!.init, "Authorization")).toBe("Bearer desktop-token");

    const textarea = screen.getByLabelText("Mensagem");
    await user.type(textarea, "Oi{Enter}");

    await waitFor(() =>
      expect(screen.getByText("Olá mundo")).toBeInTheDocument(),
    );
    expect(screen.getByRole("status")).toHaveTextContent("groq · llama");
    expect(screen.getByRole("button", { name: "Enviar" })).toBeInTheDocument();
    expect(textarea).toHaveValue("");

    const firstChat = requests.filter((r) => r.url.endsWith("/chat/stream"))[0];
    expect(firstChat.url).toBe("http://127.0.0.1:4321/api/v1/chat/stream");
    expect(header(firstChat.init, "Authorization")).toBe("Bearer desktop-token");
    expect(bodyOf(firstChat.init)).toEqual({
      messages: [{ role: "user", content: "Oi" }],
    });

    await user.type(textarea, "Tudo bem?");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    await waitFor(() =>
      expect(screen.getByText("Tudo ótimo")).toBeInTheDocument(),
    );

    const chatRequests = requests.filter((r) => r.url.endsWith("/chat/stream"));
    expect(chatRequests).toHaveLength(2);
    expect(bodyOf(chatRequests[1].init)).toEqual({
      messages: [
        { role: "user", content: "Oi" },
        { role: "assistant", content: "Olá mundo" },
        { role: "user", content: "Tudo bem?" },
      ],
      conversation_id: "conv-1",
    });
  });

  it("botão Parar cancela o stream em andamento e marca (cancelado)", async () => {
    installTauri(tauriBackendInfo());

    stubFetch((url, init) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      if (url.endsWith("/api/v1/chat/stream")) {
        return hangingSseResponse(
          [
            ["start", { conversation_id: "c-stop", provider: "fake", model: "m" }],
            ["token", { text: "Parcial" }],
          ],
          init.signal,
        );
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );

    await user.type(screen.getByLabelText("Mensagem"), "Oi{Enter}");
    await waitFor(() => expect(screen.getByText("Parcial")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Parar" })).toBeInTheDocument();

    // Troca de modo é bloqueada durante o stream.
    await user.click(screen.getByRole("button", { name: "Agente" }));
    expect(screen.getByRole("button", { name: "Chat" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    await user.click(screen.getByRole("button", { name: "Parar" }));
    await waitFor(() =>
      expect(
        screen.getByText(/Parcial[\s\S]*\(cancelado\)/),
      ).toBeInTheDocument(),
    );
    expect(screen.getByRole("button", { name: "Enviar" })).toBeInTheDocument();

    const agentButton = screen.getByRole("button", { name: "Agente" });
    await user.click(agentButton);
    expect(agentButton).toHaveAttribute("aria-pressed", "true");
  });

  it("modo agente usa confirm_tool nativo e resolve aprovação aprovada", async () => {
    const tauriCommands: Array<{ command: string; args?: Record<string, unknown> }> = [];
    installTauri((command, args) => {
      tauriCommands.push({ command, args });
      if (command === "backend_info") {
        return { base_url: "http://127.0.0.1:4321", token: "desktop-token" };
      }
      if (command === "confirm_tool") return true;
      throw new Error(`comando inesperado: ${command}`);
    });

    const { requests } = stubFetch((url, init) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      if (url.endsWith("/api/v1/agent/stream")) {
        return sseResponse([
          ["start", { objective: "apagar temporários", session_id: null }],
          [
            "approval_request",
            {
              approval_id: "ap-1",
              tool: "shell",
              args: { cmd: "rm -rf /tmp/x" },
              timeout_seconds: 180,
            },
          ],
          ["done", { content: "resultado final" }],
        ]);
      }
      if (url.endsWith("/api/v1/agent/approvals/ap-1") && init.method === "POST") {
        return jsonResponse({ approval_id: "ap-1", approved: true });
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );

    await user.click(screen.getByRole("button", { name: "Agente" }));
    expect(screen.getByRole("button", { name: "Agente" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    const textarea = screen.getByLabelText("Mensagem");
    expect(textarea).toHaveAttribute(
      "placeholder",
      expect.stringContaining("Descreva a tarefa"),
    );
    await user.type(textarea, "apagar temporários{Enter}");

    // Diálogo nativo é chamado (sem modal HTML no desktop)
    await waitFor(() =>
      expect(tauriCommands.some((c) => c.command === "confirm_tool")).toBe(true),
    );
    const confirmCommand = tauriCommands.find((c) => c.command === "confirm_tool");
    expect(confirmCommand?.args?.tool).toBe("shell");
    expect(screen.queryByRole("dialog", { name: "Aprovar execução de ferramenta" })).toBeNull();

    await waitFor(() =>
      expect(screen.getByText("resultado final")).toBeInTheDocument(),
    );
    expect(screen.getByText("Aprovado: shell")).toBeInTheDocument();

    const approvalRequest = requests.find((r) =>
      r.url.endsWith("/api/v1/agent/approvals/ap-1"),
    );
    expect(approvalRequest).toBeTruthy();
    expect(header(approvalRequest!.init, "Authorization")).toBe(
      "Bearer desktop-token",
    );
    expect(bodyOf(approvalRequest!.init)).toEqual({ approved: true });

    const agentRequest = requests.find((r) => r.url.endsWith("/api/v1/agent/stream"));
    expect(bodyOf(agentRequest!.init)).toEqual({
      objective: "apagar temporários",
    });
  });

  it("modo agente envia negação quando o diálogo nativo retorna false", async () => {
    installTauri((command) => {
      if (command === "backend_info") {
        return { base_url: "http://127.0.0.1:4321", token: "desktop-token" };
      }
      if (command === "confirm_tool") return false;
      throw new Error(`comando inesperado: ${command}`);
    });

    const { requests } = stubFetch((url) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      if (url.endsWith("/api/v1/agent/stream")) {
        return sseResponse([
          ["start", { objective: "tarefa", session_id: null }],
          [
            "approval_request",
            {
              approval_id: "ap-2",
              tool: "shell",
              args: { cmd: "ls" },
              timeout_seconds: 180,
            },
          ],
          ["done", { content: "concluído sem executar" }],
        ]);
      }
      if (url.endsWith("/api/v1/agent/approvals/ap-2")) {
        return jsonResponse({ approval_id: "ap-2", approved: false });
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );

    await user.click(screen.getByRole("button", { name: "Agente" }));
    await user.type(screen.getByLabelText("Mensagem"), "tarefa{Enter}");

    await waitFor(() =>
      expect(screen.getByText("Negado: shell")).toBeInTheDocument(),
    );
    const approvalRequest = requests.find((r) =>
      r.url.endsWith("/api/v1/agent/approvals/ap-2"),
    );
    expect(bodyOf(approvalRequest!.init)).toEqual({ approved: false });
  });

  it("modo agente informa expiração quando a aprovação retorna 404", async () => {
    installTauri((command) => {
      if (command === "backend_info") {
        return { base_url: "http://127.0.0.1:4321", token: "desktop-token" };
      }
      if (command === "confirm_tool") return true;
      throw new Error(`comando inesperado: ${command}`);
    });

    stubFetch((url) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      if (url.endsWith("/api/v1/agent/stream")) {
        return sseResponse([
          ["start", { objective: "analisar", session_id: null }],
          [
            "approval_request",
            {
              approval_id: "ap-expirada",
              tool: "analyze_file",
              args: { file: "/tmp/relatorio.pdf" },
              timeout_seconds: 600,
            },
          ],
          ["done", { content: "cancelado" }],
        ]);
      }
      if (url.endsWith("/api/v1/agent/approvals/ap-expirada")) {
        return jsonResponse({ detail: "Aprovação inexistente ou expirada" }, 404, "Not Found");
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );
    await user.click(screen.getByRole("button", { name: "Agente" }));
    await user.type(screen.getByLabelText("Mensagem"), "analisar{Enter}");

    await waitFor(() =>
      expect(
        screen.getByText(/A aprovação expirou antes da confirmação/i),
      ).toBeInTheDocument(),
    );
  });

  it("modo navegador exibe login, mostra erro e autentica com sucesso", async () => {
    const { requests } = stubFetch((url, init) => {
      if (url.endsWith("/api/v1/auth/login")) {
        const body = bodyOf(init) as { username: string; password: string };
        if (body.password === "errada") {
          return jsonResponse({ detail: "Credenciais inválidas" }, 401, "Unauthorized");
        }
        return jsonResponse({
          token: "jwt-123",
          session_id: "sess-1",
          username: body.username,
        });
      }
      if (url.endsWith("/api/v1/auth/me")) {
        return jsonResponse({
          username: "alice",
          active: true,
          roles: ["user"],
          permissions: ["chat:send"],
        });
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Entrar" })).toBeInTheDocument(),
    );

    await user.type(screen.getByLabelText("Usuário"), "alice");
    await user.type(screen.getByLabelText("Senha"), "errada");
    await user.click(screen.getByRole("button", { name: "Entrar" }));

    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("Credenciais inválidas"),
    );
    expect(screen.getByRole("button", { name: "Entrar" })).toBeInTheDocument();

    await user.clear(screen.getByLabelText("Senha"));
    await user.type(screen.getByLabelText("Senha"), "certa");
    await user.click(screen.getByRole("button", { name: "Entrar" }));

    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · alice"),
    );
    expect(window.localStorage.getItem("ryo.desktop.token")).toBe("jwt-123");
    expect(screen.getByLabelText("Mensagem")).toBeInTheDocument();

    const loginCalls = requests.filter((r) => r.url.endsWith("/auth/login"));
    expect(loginCalls).toHaveLength(2);
    expect(loginCalls[1].url).toBe("/api/v1/auth/login");
    expect(header(loginCalls[1].init, "Authorization")).toBeUndefined();
    const meCall = requests.find((r) => r.url.endsWith("/auth/me"));
    expect(header(meCall!.init, "Authorization")).toBe("Bearer jwt-123");
  });

  it("modo navegador permite criar conta e faz login em seguida", async () => {
    const { requests } = stubFetch((url, init) => {
      if (url.endsWith("/api/v1/auth/register")) {
        expect(bodyOf(init)).toEqual({ username: "bob", password: "nova-senha" });
        return jsonResponse(
          { message: "Usuário criado com sucesso", username: "bob" },
          200,
          "OK",
        );
      }
      if (url.endsWith("/api/v1/auth/login")) {
        expect(bodyOf(init)).toEqual({ username: "bob", password: "nova-senha" });
        return jsonResponse({
          token: "jwt-bob",
          session_id: "sess-bob",
          username: "bob",
        });
      }
      if (url.endsWith("/api/v1/auth/me")) {
        return jsonResponse({
          username: "bob",
          active: true,
          roles: ["user"],
          permissions: [],
        });
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Criar uma conta" })).toBeInTheDocument(),
    );

    await user.click(screen.getByRole("button", { name: "Criar uma conta" }));
    await user.type(screen.getByLabelText("Usuário"), "bob");
    await user.type(screen.getByLabelText("Senha"), "nova-senha");
    await user.click(screen.getByRole("button", { name: "Criar conta" }));

    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · bob"),
    );
    expect(requests.map((r) => r.url)).toEqual([
      "/api/v1/auth/register",
      "/api/v1/auth/login",
      "/api/v1/auth/me",
    ]);
    expect(window.localStorage.getItem("ryo.desktop.token")).toBe("jwt-bob");
  });

  it("mostra status offline quando o bootstrap Tauri falha", async () => {
    installTauri((command) => {
      if (command === "backend_info") {
        throw new Error("sidecar indisponível");
      }
      throw new Error(`comando inesperado: ${command}`);
    });

    render(<App />);

    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent(
        "offline: sidecar indisponível",
      ),
    );
    expect(screen.getByLabelText("Mensagem")).toBeInTheDocument();
  });

  it("erro HTTP do stream vira mensagem de erro e status de conexão", async () => {
    installTauri(tauriBackendInfo());
    stubFetch((url) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      if (url.endsWith("/api/v1/chat/stream")) {
        return jsonResponse(
          { detail: "Nenhum provedor de IA configurado." },
          503,
          "Service Unavailable",
        );
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );

    await user.type(screen.getByLabelText("Mensagem"), "Oi{Enter}");

    await waitFor(() =>
      expect(
        screen.getByText("Erro: Nenhum provedor de IA configurado."),
      ).toBeInTheDocument(),
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "erro de conexão com o backend",
    );
    expect(screen.getByRole("button", { name: "Enviar" })).toBeInTheDocument();
  });

  it("evento SSE de erro substitui a resposta do assistente", async () => {
    installTauri(tauriBackendInfo());
    stubFetch((url) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      if (url.endsWith("/api/v1/chat/stream")) {
        return sseResponse([
          ["start", { conversation_id: "c-err", provider: "p", model: "m" }],
          ["error", { detail: "falha no provedor" }],
        ]);
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );

    await user.type(screen.getByLabelText("Mensagem"), "Oi{Enter}");

    await waitFor(() =>
      expect(screen.getByText("Erro: falha no provedor")).toBeInTheDocument(),
    );
    expect(screen.getByRole("button", { name: "Enviar" })).toBeInTheDocument();
  });

  it("botão + envia arquivo por multipart e anexa attachment_ids no chat", async () => {
    installTauri(tauriBackendInfo());
    const { requests } = stubFetch((url) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      if (url.endsWith("/api/v1/attachments")) {
        return jsonResponse({
          id: "att-1",
          filename: "nota.txt",
          file_type: ".txt",
          mime_type: "text/plain",
          kind: "document",
          file_size: 5,
          width: null,
          height: null,
          created_at: "2026-01-01T00:00:00Z",
        });
      }
      if (url.endsWith("/api/v1/chat/stream")) {
        return sseResponse([
          ["start", { conversation_id: "c-1", provider: "p", model: "m" }],
          ["token", { text: "ok" }],
          ["done", { content: "ok", conversation_id: "c-1" }],
        ]);
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );

    const input = screen.getByLabelText("Selecionar arquivos");
    expect(input).toHaveAttribute("type", "file");
    expect(input).toHaveAttribute("multiple");
    expect(screen.getByRole("button", { name: "Anexar arquivos ou imagens" })).toBeInTheDocument();

    const file = new File(["12345"], "nota.txt", { type: "text/plain" });
    await user.upload(input, file);

    await waitFor(() =>
      expect(screen.getByText(/pronto/)).toBeInTheDocument(),
    );
    expect(screen.getByText("nota.txt")).toBeInTheDocument();

    const uploadRequest = requests.find((r) =>
      r.url.endsWith("/api/v1/attachments"),
    );
    expect(uploadRequest).toBeTruthy();
    expect(uploadRequest!.init.method).toBe("POST");
    expect(header(uploadRequest!.init, "Authorization")).toBe(
      "Bearer desktop-token",
    );
    expect(header(uploadRequest!.init, "Content-Type")).toBeUndefined();
    expect(uploadRequest!.init.body).toBeInstanceOf(FormData);
    const uploaded = (uploadRequest!.init.body as FormData).get("file") as File;
    expect(uploaded).toBeInstanceOf(File);
    expect(uploaded.name).toBe("nota.txt");
    expect(uploaded.size).toBe(5);

    await user.type(screen.getByLabelText("Mensagem"), "Resuma");
    await user.click(screen.getByRole("button", { name: "Enviar" }));
    await waitFor(() => expect(screen.getByText("ok")).toBeInTheDocument());

    const chatRequest = requests.find((r) =>
      r.url.endsWith("/api/v1/chat/stream"),
    );
    expect(bodyOf(chatRequest!.init)).toEqual({
      messages: [{ role: "user", content: "Resuma" }],
      attachment_ids: ["att-1"],
    });
    expect(screen.getByText("nota.txt")).toBeInTheDocument();
    expect(
      screen.queryByRole("list", { name: "Anexos" }),
    ).not.toBeInTheDocument();
  });

  it("erro de upload bloqueia o envio até o anexo ser removido", async () => {
    installTauri(tauriBackendInfo());
    const { requests } = stubFetch((url) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      if (url.endsWith("/api/v1/attachments")) {
        return jsonResponse(
          { detail: "Arquivo excede o limite de 20 MB" },
          413,
          "Payload Too Large",
        );
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );

    const file = new File([new Uint8Array(16)], "grande.pdf", {
      type: "application/pdf",
    });
    await user.upload(screen.getByLabelText("Selecionar arquivos"), file);

    await waitFor(() =>
      expect(
        screen.getByText("Arquivo excede o limite de 20 MB"),
      ).toBeInTheDocument(),
    );
    expect(requests.filter((r) => r.url.endsWith("/api/v1/attachments"))).toHaveLength(1);

    await user.type(screen.getByLabelText("Mensagem"), "oi");
    expect(screen.getByRole("button", { name: "Enviar" })).toBeDisabled();

    await user.click(
      screen.getByRole("button", { name: "Remover anexo grande.pdf" }),
    );
    expect(
      screen.queryByText("Arquivo excede o limite de 20 MB"),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Enviar" })).toBeEnabled();
  });

  it("valida formato não suportado localmente sem chamar o upload", async () => {
    installTauri(tauriBackendInfo());
    const { requests } = stubFetch((url) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup({ applyAccept: false });
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );

    await user.upload(
      screen.getByLabelText("Selecionar arquivos"),
      new File(["MZ"], "virus.exe", { type: "application/x-msdownload" }),
    );

    expect(
      screen.getByText("Formato não suportado: virus.exe"),
    ).toBeInTheDocument();
    expect(
      requests.some((r) => r.url.endsWith("/api/v1/attachments")),
    ).toBe(false);
  });

  it("exibe prévia de imagem e revoga object URL ao remover o anexo", async () => {
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    const createObjectURL = vi.fn(() => "blob:ryo-preview");
    const revokeObjectURL = vi.fn();
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      writable: true,
      value: createObjectURL,
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      writable: true,
      value: revokeObjectURL,
    });

    try {
      installTauri(tauriBackendInfo());
      stubFetch((url) => {
        if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
        if (url.endsWith("/api/v1/attachments")) {
          return jsonResponse({
            id: "att-img",
            filename: "foto.png",
            file_type: ".png",
            mime_type: "image/png",
            kind: "image",
            file_size: 8,
            width: 4,
            height: 3,
            created_at: "2026-01-01T00:00:00Z",
          });
        }
        throw new Error(`URL inesperada: ${url}`);
      });

      const user = userEvent.setup();
      render(<App />);
      await waitFor(() =>
        expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
      );

      await user.upload(
        screen.getByLabelText("Selecionar arquivos"),
        new File([new Uint8Array([1, 2, 3, 4, 5, 6, 7, 8])], "foto.png", {
          type: "image/png",
        }),
      );

      const preview = await screen.findByAltText("Prévia de foto.png");
      expect(preview).toHaveAttribute("src", "blob:ryo-preview");
      expect(createObjectURL).toHaveBeenCalledTimes(1);

      await user.click(
        screen.getByRole("button", { name: "Remover anexo foto.png" }),
      );
      expect(revokeObjectURL).toHaveBeenCalledWith("blob:ryo-preview");
      expect(
        screen.queryByAltText("Prévia de foto.png"),
      ).not.toBeInTheDocument();
    } finally {
      Object.defineProperty(URL, "createObjectURL", {
        configurable: true,
        writable: true,
        value: originalCreate,
      });
      Object.defineProperty(URL, "revokeObjectURL", {
        configurable: true,
        writable: true,
        value: originalRevoke,
      });
    }
  });

  it("modo agente envia anexo sem texto usando o objetivo padrão", async () => {
    installTauri(tauriBackendInfo());
    const { requests } = stubFetch((url) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      if (url.endsWith("/api/v1/attachments")) {
        return jsonResponse({
          id: "att-doc",
          filename: "briefing.txt",
          file_type: ".txt",
          mime_type: "text/plain",
          kind: "document",
          file_size: 12,
          width: null,
          height: null,
          created_at: "2026-01-01T00:00:00Z",
        });
      }
      if (url.endsWith("/api/v1/agent/stream")) {
        return sseResponse([
          [
            "start",
            { objective: "Analise os anexos enviados.", session_id: null },
          ],
          ["token", { text: "analisado" }],
          ["done", { content: "analisado" }],
        ]);
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );

    await user.click(screen.getByRole("button", { name: "Agente" }));
    await user.upload(
      screen.getByLabelText("Selecionar arquivos"),
      new File(["conteudo"], "briefing.txt", { type: "text/plain" }),
    );

    await waitFor(() =>
      expect(screen.getByText(/pronto/)).toBeInTheDocument(),
    );
    const sendButton = screen.getByRole("button", { name: "Enviar" });
    expect(sendButton).toBeEnabled();
    await user.click(sendButton);

    await waitFor(() =>
      expect(screen.getByText("analisado")).toBeInTheDocument(),
    );
    const agentRequest = requests.find((r) =>
      r.url.endsWith("/api/v1/agent/stream"),
    );
    expect(bodyOf(agentRequest!.init)).toEqual({
      objective: "Analise os anexos enviados.",
      attachment_ids: ["att-doc"],
    });
    expect(screen.getByText("briefing.txt")).toBeInTheDocument();
  });

  it("botão + no Tauri usa seletor nativo select_files para múltiplos formatos, cancelamento, erro e deduplicação", async () => {
    let selectCall = 0;
    const invoke = vi.fn(async (command: string) => {
      if (command === "backend_info") {
        return { base_url: "http://127.0.0.1:4321", token: "tok-desktop" };
      }
      if (command === "select_files") {
        selectCall += 1;
        if (selectCall === 1) {
          // Cancelamento do diálogo
          return [];
        }
        if (selectCall === 2) {
          return [
            {
              name: "contrato.pdf",
              size: 4,
              mime_type: "application/pdf",
              data_base64: "JVBERg==",
              error: null,
            },
            {
              name: "notas.md",
              size: 5,
              mime_type: "text/plain",
              data_base64: "IyBPbGE=",
              error: null,
            },
            {
              name: "gigante.docx",
              size: 25 * 1024 * 1024,
              mime_type:
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
              data_base64: "",
              error: "Arquivo excede o limite de 20 MB.",
            },
          ];
        }
        // Seleção duplicada de contrato.pdf deve ser ignorada
        return [
          {
            name: "contrato.pdf",
            size: 4,
            mime_type: "application/pdf",
            data_base64: "JVBERg==",
            error: null,
          },
        ];
      }
      throw new Error(`comando inesperado: ${command}`);
    });
    installTauri(invoke);

    let uploadIndex = 0;
    const { requests } = stubFetch((url) => {
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      if (url.endsWith("/api/v1/attachments")) {
        uploadIndex += 1;
        const isPdf = uploadIndex === 1;
        return jsonResponse({
          id: isPdf ? "att-pdf" : "att-md",
          filename: isPdf ? "contrato.pdf" : "notas.md",
          file_type: isPdf ? ".pdf" : ".md",
          mime_type: isPdf ? "application/pdf" : "text/plain",
          kind: "document",
          file_size: isPdf ? 4 : 5,
          width: null,
          height: null,
          created_at: "2026-01-01T00:00:00Z",
        });
      }
      if (url.endsWith("/api/v1/chat/stream")) {
        return sseResponse([
          ["start", { conversation_id: "c-native", provider: "groq", model: "llama" }],
          ["token", { text: "recebido" }],
          ["done", { conversation_id: "c-native", content: "recebido" }],
        ]);
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
    );

    const plusBtn = screen.getByRole("button", { name: "Anexar arquivos ou imagens" });

    // 1. Cancelamento não adiciona chips nem erro
    await user.click(plusBtn);
    expect(screen.queryByRole("list", { name: "Anexos" })).not.toBeInTheDocument();

    // 2. Seleção múltipla com PDF, MD e erro de tamanho
    await user.click(plusBtn);
    await waitFor(() => {
      expect(screen.getByText("contrato.pdf")).toBeInTheDocument();
      expect(screen.getByText("notas.md")).toBeInTheDocument();
      expect(screen.getByText("gigante.docx")).toBeInTheDocument();
      expect(screen.getByText("Arquivo excede o limite de 20 MB.")).toBeInTheDocument();
    });

    // Envio bloqueado enquanto houver chip com erro
    await user.type(screen.getByLabelText("Mensagem"), "Analise");
    expect(screen.getByRole("button", { name: "Enviar" })).toBeDisabled();

    // 3. Seleção duplicada não faz terceiro upload
    await user.click(plusBtn);
    expect(requests.filter((r) => r.url.endsWith("/api/v1/attachments"))).toHaveLength(2);

    // Remove o chip com erro e envia
    await user.click(screen.getByRole("button", { name: "Remover anexo gigante.docx" }));
    expect(screen.queryByText("gigante.docx")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Enviar" })).toBeEnabled();

    await user.click(screen.getByRole("button", { name: "Enviar" }));
    await waitFor(() =>
      expect(screen.getByText("recebido")).toBeInTheDocument(),
    );

    const chatRequest = requests.find((r) => r.url.endsWith("/api/v1/chat/stream"));
    expect(bodyOf(chatRequest!.init)).toEqual({
      messages: [{ role: "user", content: "Analise" }],
      attachment_ids: ["att-pdf", "att-md"],
    });
  });
});
