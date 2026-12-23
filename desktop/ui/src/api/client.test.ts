import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ApiClient,
  ApiError,
  extractErrorDetail,
  normalizeBaseUrl,
} from "./client";
import { formatSSE, jsonResponse, streamFromStrings } from "../test/http";

function mockFetch(
  handler: (url: string, init: RequestInit) => Promise<unknown> | unknown,
) {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    return (await handler(url, init ?? {})) as Response;
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ApiClient", () => {
  it("normaliza baseUrl e envia Authorization/Content-Type", async () => {
    const fetchMock = mockFetch((url, init) => {
      expect(url).toBe("http://127.0.0.1:9000/api/v1/auth/me");
      expect(init.method ?? "GET").toBe("GET");
      const headers = init.headers as Record<string, string>;
      expect(headers.Authorization).toBe("Bearer tok-123");
      expect(headers["Content-Type"]).toBeUndefined();
      return jsonResponse({ username: "alice", active: true, roles: ["admin"], permissions: [] });
    });

    const client = new ApiClient({
      baseUrl: "http://127.0.0.1:9000/",
      token: "tok-123",
    });
    const me = await client.me();

    expect(normalizeBaseUrl("http://x///")).toBe("http://x");
    expect(me.username).toBe("alice");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("omite Authorization quando token está vazio", async () => {
    mockFetch((_url, init) => {
      const headers = init.headers as Record<string, string>;
      expect(headers.Authorization).toBeUndefined();
      return jsonResponse({ token: "t", session_id: "s", username: "u" });
    });

    const client = new ApiClient({ baseUrl: "", token: "" });
    await client.login("u", "senha");
  });

  it("login, register e resolveApproval usam os endpoints corretos", async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    mockFetch((url, init) => {
      calls.push({ url, init });
      if (url.endsWith("/auth/login")) {
        return jsonResponse({ token: "jwt", session_id: "sid", username: "alice" });
      }
      if (url.endsWith("/auth/register")) {
        return jsonResponse({ message: "ok", username: "alice" }, 201, "Created");
      }
      if (url.includes("/agent/approvals/")) {
        return jsonResponse({ approval_id: "a/1", approved: true });
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const client = new ApiClient({ baseUrl: "http://api", token: "tok" });
    const login = await client.login("alice", "segredo");
    expect(login.token).toBe("jwt");

    const register = await client.register({ username: "alice", password: "segredo" });
    expect(register.message).toBe("ok");

    const approval = await client.resolveApproval("a/1", true);
    expect(approval.approved).toBe(true);

    expect(calls[0].url).toBe("http://api/api/v1/auth/login");
    expect(calls[0].init.method).toBe("POST");
    expect(JSON.parse(String(calls[0].init.body))).toEqual({
      username: "alice",
      password: "segredo",
    });

    expect(calls[2].url).toBe("http://api/api/v1/agent/approvals/a%2F1");
    expect(JSON.parse(String(calls[2].init.body))).toEqual({ approved: true });
  });

  it("get, save e delete de configurações de IA usam os endpoints e métodos corretos", async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    mockFetch((url, init) => {
      calls.push({ url, init });
      if (url.endsWith("/settings/ai") && (!init.method || init.method === "GET")) {
        return jsonResponse({
          providers: [],
          active: {
            provider: "groq",
            model_name: "openai/gpt-oss-120b",
            has_api_key: false,
            source: "env",
          },
        });
      }
      if (url.endsWith("/settings/ai") && init.method === "PUT") {
        return jsonResponse({
          provider: "openai",
          model_name: "gpt-4o-mini",
          has_api_key: true,
          api_key_masked: "••••5678",
          source: "user",
        });
      }
      if (url.endsWith("/settings/ai") && init.method === "DELETE") {
        return jsonResponse({ message: "removido" });
      }
      throw new Error(`URL inesperada: ${url}`);
    });

    const client = new ApiClient({ baseUrl: "http://api", token: "tok" });
    const loaded = await client.getAISettings();
    expect(loaded.active?.provider).toBe("groq");

    const saved = await client.saveAISettings({
      provider: "openai",
      api_key: "sk-secreta-5678",
      model_name: "gpt-4o-mini",
    });
    expect(saved.api_key_masked).toBe("••••5678");

    const removed = await client.deleteAISettings();
    expect(removed.message).toBe("removido");

    expect(calls.map((c) => c.init.method ?? "GET")).toEqual(["GET", "PUT", "DELETE"]);
    expect(JSON.parse(String(calls[1].init.body))).toEqual({
      provider: "openai",
      api_key: "sk-secreta-5678",
      model_name: "gpt-4o-mini",
    });
  });

  it("converte erros HTTP em ApiError com detail", async () => {
    mockFetch(() => jsonResponse({ detail: "Credenciais inválidas" }, 401, "Unauthorized"));
    const client = new ApiClient({ baseUrl: "http://api", token: "" });

    await expect(client.login("alice", "errada")).rejects.toMatchObject({
      name: "ApiError",
      status: 401,
      message: "Credenciais inválidas",
    });

    mockFetch(() => jsonResponse({ detail: [{ msg: "campo inválido" }] }, 422, "Unprocessable Entity"));
    await expect(client.login("alice", "x")).rejects.toMatchObject({
      status: 422,
      message: JSON.stringify([{ msg: "campo inválido" }]),
    });

    mockFetch(() => ({ ok: false, status: 503, statusText: "Service Unavailable", json: async () => { throw new Error("não-json"); } }));
    await expect(client.login("alice", "x")).rejects.toMatchObject({
      status: 503,
      message: "503 Service Unavailable",
    });
  });

  it("extractErrorDetail lida com formatos distintos", () => {
    expect(extractErrorDetail(400, "Bad Request", { detail: "x" })).toBe("x");
    expect(extractErrorDetail(404, "Not Found", null)).toBe("404 Not Found");
    expect(new ApiError(403, "negado").status).toBe(403);
  });

  it("chatStream envia payload autenticado e despacha eventos SSE", async () => {
    const events = vi.fn();
    const fetchMock = mockFetch((url, init) => {
      expect(url).toBe("http://api/api/v1/chat/stream");
      expect(init.method).toBe("POST");
      const headers = init.headers as Record<string, string>;
      expect(headers.Authorization).toBe("Bearer tok");
      expect(JSON.parse(String(init.body))).toEqual({
        messages: [{ role: "user", content: "Oi" }],
        conversation_id: "c1",
      });
      return {
        ok: true,
        status: 200,
        statusText: "OK",
        body: streamFromStrings([
          formatSSE([["start", { conversation_id: "c1", provider: "p", model: "m" }]]),
          formatSSE([["token", { text: "Olá" }]]),
          formatSSE([["done", { content: "Olá", conversation_id: "c1" }]]),
        ]),
        json: async () => ({}),
      };
    });

    const client = new ApiClient({ baseUrl: "http://api", token: "tok" });
    const signal = new AbortController().signal;
    await client.chatStream(
      {
        messages: [{ role: "user", content: "Oi" }],
        conversation_id: "c1",
      },
      {
        start: (data) => events("start", data),
        token: (data) => events("token", data),
        done: (data) => events("done", data),
      },
      signal,
    );

    expect(fetchMock.mock.calls[0][1]?.signal).toBe(signal);
    expect(events.mock.calls).toEqual([
      ["start", { conversation_id: "c1", provider: "p", model: "m" }],
      ["token", { text: "Olá" }],
      ["done", { content: "Olá", conversation_id: "c1" }],
    ]);
  });

  it("uploadAttachment envia multipart autenticado sem Content-Type JSON", async () => {
    const fetchMock = mockFetch((url, init) => {
      expect(url).toBe("http://api/api/v1/attachments");
      expect(init.method).toBe("POST");
      const headers = init.headers as Record<string, string>;
      expect(headers.Authorization).toBe("Bearer tok");
      expect(headers["Content-Type"]).toBeUndefined();
      expect(init.body).toBeInstanceOf(FormData);
      const form = init.body as FormData;
      const file = form.get("file");
      expect(file).toBeInstanceOf(File);
      expect((file as File).name).toBe("nota.txt");
      expect((file as File).size).toBe(5);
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
    });

    const client = new ApiClient({ baseUrl: "http://api", token: "tok" });
    const result = await client.uploadAttachment(
      new File(["12345"], "nota.txt", { type: "text/plain" }),
    );

    expect(result).toMatchObject({
      id: "att-1",
      filename: "nota.txt",
      kind: "document",
      file_size: 5,
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("agentStream falha quando resposta não tem corpo", async () => {
    mockFetch(() => ({ ok: true, status: 200, statusText: "OK", body: null, json: async () => ({}) }));
    const client = new ApiClient({ baseUrl: "http://api", token: "tok" });
    await expect(
      client.agentStream({ objective: "x" }, {}),
    ).rejects.toThrow("Resposta SSE sem corpo");
  });
});
