import { consumeSSEStream, type SSEHandlers } from "./sse";
import type {
  AgentEventMap,
  AgentRequest,
  ApprovalResponse,
  ChatEventMap,
  ChatRequestPayload,
  EventHandlers,
  RegisterRequest,
  RegisterResponse,
  TokenResponse,
  UserInfo,
} from "./types";

export interface ConnectionConfig {
  baseUrl: string;
  token: string;
}

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
  }
}

export function extractErrorDetail(
  status: number,
  statusText: string,
  body: unknown,
): string {
  if (body !== null && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (detail !== undefined) return JSON.stringify(detail);
  }
  return `${status} ${statusText}`.trim();
}

export function normalizeBaseUrl(baseUrl: string): string {
  return baseUrl.replace(/\/+$/, "");
}

function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

export class ApiClient {
  readonly baseUrl: string;
  readonly token: string;

  constructor(connection: ConnectionConfig) {
    this.baseUrl = normalizeBaseUrl(connection.baseUrl);
    this.token = connection.token;
  }

  private headers(extra?: HeadersInit): Record<string, string> {
    const extraHeaders =
      extra && !(extra instanceof Headers) && !Array.isArray(extra)
        ? (extra as Record<string, string>)
        : {};
    return {
      ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}),
      ...extraHeaders,
    };
  }

  async request(path: string, init: RequestInit = {}): Promise<Response> {
    const headers: Record<string, string> = {
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...this.headers(init.headers),
    };

    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}${path}`, { ...init, headers });
    } catch (err) {
      throw new Error(errorMessage(err));
    }

    if (!response.ok) {
      let body: unknown = null;
      try {
        body = await response.json();
      } catch {
        // corpo não-JSON
      }
      throw new ApiError(
        response.status,
        extractErrorDetail(response.status, response.statusText, body),
      );
    }

    return response;
  }

  async json<T>(path: string, init: RequestInit = {}): Promise<T> {
    const response = await this.request(path, init);
    return (await response.json()) as T;
  }

  login(username: string, password: string): Promise<TokenResponse> {
    return this.json<TokenResponse>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
  }

  register(payload: RegisterRequest): Promise<RegisterResponse> {
    return this.json<RegisterResponse>("/api/v1/auth/register", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  me(): Promise<UserInfo> {
    return this.json<UserInfo>("/api/v1/auth/me");
  }

  resolveApproval(
    approvalId: string,
    approved: boolean,
  ): Promise<ApprovalResponse> {
    return this.json<ApprovalResponse>(
      `/api/v1/agent/approvals/${encodeURIComponent(approvalId)}`,
      {
        method: "POST",
        body: JSON.stringify({ approved }),
      },
    );
  }

  private async stream(
    path: string,
    payload: unknown,
    handlers: SSEHandlers,
    signal?: AbortSignal,
  ): Promise<void> {
    const response = await this.request(path, {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    });

    if (!response.body) {
      throw new Error("Resposta SSE sem corpo");
    }

    await consumeSSEStream(response.body, handlers);
  }

  chatStream(
    payload: ChatRequestPayload,
    handlers: EventHandlers<ChatEventMap>,
    signal?: AbortSignal,
  ): Promise<void> {
    return this.stream(
      "/api/v1/chat/stream",
      payload,
      handlers as SSEHandlers,
      signal,
    );
  }

  agentStream(
    payload: AgentRequest,
    handlers: EventHandlers<AgentEventMap>,
    signal?: AbortSignal,
  ): Promise<void> {
    return this.stream(
      "/api/v1/agent/stream",
      payload,
      handlers as SSEHandlers,
      signal,
    );
  }
}

export { errorMessage };
