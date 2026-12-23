import { consumeSSEStream, type SSEHandlers } from "./sse";
import type {
  AISettingsResponse,
  AISettingsStatus,
  AISettingsUpdateRequest,
  AgentEventMap,
  AgentRequest,
  ApprovalResponse,
  AttachmentResponse,
  ChatEventMap,
  ChatRequestPayload,
  EventHandlers,
  MessageResponse,
  ObservabilityMetricsResponse,
  ObservabilitySummaryResponse,
  ObservabilityTracesResponse,
  PluginCatalogEntry,
  PluginInstallationResponse,
  PluginInstallRequest,
  RegisterRequest,
  RegisterResponse,
  SchedulerHealthResponse,
  SchedulerJobCreateRequest,
  SchedulerJobResponse,
  SchedulerJobRunResponse,
  SchedulerJobUpdateRequest,
  TokenResponse,
  UserInfo,
  WorkflowCreateRequest,
  WorkflowResponse,
  WorkflowRunResponse,
  WorkflowUpdateRequest,
  WorkflowValidateRequest,
  WorkflowValidationResponse,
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

function buildQuery(
  params: Record<string, string | number | null | undefined>,
): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === "") continue;
    search.set(key, String(value));
  }
  const query = search.toString();
  return query ? `?${query}` : "";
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
    const hasBody = init.body !== undefined && init.body !== null;
    const isFormData =
      typeof FormData !== "undefined" && init.body instanceof FormData;
    const headers: Record<string, string> = {
      ...(hasBody && !isFormData ? { "Content-Type": "application/json" } : {}),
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

  getAISettings(): Promise<AISettingsResponse> {
    return this.json<AISettingsResponse>("/api/v1/settings/ai");
  }

  saveAISettings(payload: AISettingsUpdateRequest): Promise<AISettingsStatus> {
    return this.json<AISettingsStatus>("/api/v1/settings/ai", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  }

  deleteAISettings(): Promise<{ message: string }> {
    return this.json<{ message: string }>("/api/v1/settings/ai", {
      method: "DELETE",
    });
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

  uploadAttachment(
    file: File,
    signal?: AbortSignal,
  ): Promise<AttachmentResponse> {
    const form = new FormData();
    form.append("file", file, file.name);
    return this.json<AttachmentResponse>("/api/v1/attachments", {
      method: "POST",
      body: form,
      signal,
    });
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

  // --- Fase 4: plugins/marketplace -------------------------------------

  listPluginsCatalog(options: {
    query?: string;
    capability?: string;
  } = {}): Promise<PluginCatalogEntry[]> {
    const query = buildQuery({
      query: options.query,
      capability: options.capability,
    });
    return this.json<PluginCatalogEntry[]>(`/api/v1/plugins/catalog${query}`);
  }

  listInstalledPlugins(): Promise<PluginInstallationResponse[]> {
    return this.json<PluginInstallationResponse[]>(
      "/api/v1/plugins/installed",
    );
  }

  getInstalledPlugin(pluginId: string): Promise<PluginInstallationResponse> {
    return this.json<PluginInstallationResponse>(
      `/api/v1/plugins/installed/${encodeURIComponent(pluginId)}`,
    );
  }

  installPlugin(
    payload: PluginInstallRequest,
  ): Promise<PluginInstallationResponse> {
    return this.json<PluginInstallationResponse>("/api/v1/plugins/install", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  enablePlugin(pluginId: string): Promise<PluginInstallationResponse> {
    return this.json<PluginInstallationResponse>(
      `/api/v1/plugins/${encodeURIComponent(pluginId)}/enable`,
      { method: "POST" },
    );
  }

  disablePlugin(pluginId: string): Promise<PluginInstallationResponse> {
    return this.json<PluginInstallationResponse>(
      `/api/v1/plugins/${encodeURIComponent(pluginId)}/disable`,
      { method: "POST" },
    );
  }

  uninstallPlugin(pluginId: string): Promise<MessageResponse> {
    return this.json<MessageResponse>(
      `/api/v1/plugins/${encodeURIComponent(pluginId)}`,
      { method: "DELETE" },
    );
  }

  // --- Fase 4: workflows ------------------------------------------------

  listWorkflows(): Promise<WorkflowResponse[]> {
    return this.json<WorkflowResponse[]>("/api/v1/workflows");
  }

  validateWorkflow(
    payload: WorkflowValidateRequest,
  ): Promise<WorkflowValidationResponse> {
    return this.json<WorkflowValidationResponse>("/api/v1/workflows/validate", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  createWorkflow(payload: WorkflowCreateRequest): Promise<WorkflowResponse> {
    return this.json<WorkflowResponse>("/api/v1/workflows", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  getWorkflow(workflowId: string): Promise<WorkflowResponse> {
    return this.json<WorkflowResponse>(
      `/api/v1/workflows/${encodeURIComponent(workflowId)}`,
    );
  }

  updateWorkflow(
    workflowId: string,
    payload: WorkflowUpdateRequest,
  ): Promise<WorkflowResponse> {
    return this.json<WorkflowResponse>(
      `/api/v1/workflows/${encodeURIComponent(workflowId)}`,
      { method: "PUT", body: JSON.stringify(payload) },
    );
  }

  deleteWorkflow(workflowId: string): Promise<MessageResponse> {
    return this.json<MessageResponse>(
      `/api/v1/workflows/${encodeURIComponent(workflowId)}`,
      { method: "DELETE" },
    );
  }

  runWorkflow(workflowId: string): Promise<WorkflowRunResponse> {
    return this.json<WorkflowRunResponse>(
      `/api/v1/workflows/${encodeURIComponent(workflowId)}/run`,
      { method: "POST" },
    );
  }

  listWorkflowRuns(workflowId: string): Promise<WorkflowRunResponse[]> {
    return this.json<WorkflowRunResponse[]>(
      `/api/v1/workflows/${encodeURIComponent(workflowId)}/runs`,
    );
  }

  // --- Fase 4: scheduler ------------------------------------------------

  listSchedulerJobs(): Promise<SchedulerJobResponse[]> {
    return this.json<SchedulerJobResponse[]>("/api/v1/scheduler/jobs");
  }

  createSchedulerJob(
    payload: SchedulerJobCreateRequest,
  ): Promise<SchedulerJobResponse> {
    return this.json<SchedulerJobResponse>("/api/v1/scheduler/jobs", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  getSchedulerJob(jobId: string): Promise<SchedulerJobResponse> {
    return this.json<SchedulerJobResponse>(
      `/api/v1/scheduler/jobs/${encodeURIComponent(jobId)}`,
    );
  }

  updateSchedulerJob(
    jobId: string,
    payload: SchedulerJobUpdateRequest,
  ): Promise<SchedulerJobResponse> {
    return this.json<SchedulerJobResponse>(
      `/api/v1/scheduler/jobs/${encodeURIComponent(jobId)}`,
      { method: "PATCH", body: JSON.stringify(payload) },
    );
  }

  deleteSchedulerJob(jobId: string): Promise<MessageResponse> {
    return this.json<MessageResponse>(
      `/api/v1/scheduler/jobs/${encodeURIComponent(jobId)}`,
      { method: "DELETE" },
    );
  }

  runSchedulerJobNow(jobId: string): Promise<SchedulerJobRunResponse> {
    return this.json<SchedulerJobRunResponse>(
      `/api/v1/scheduler/jobs/${encodeURIComponent(jobId)}/run`,
      { method: "POST" },
    );
  }

  listSchedulerJobRuns(jobId: string): Promise<SchedulerJobRunResponse[]> {
    return this.json<SchedulerJobRunResponse[]>(
      `/api/v1/scheduler/jobs/${encodeURIComponent(jobId)}/runs`,
    );
  }

  getSchedulerHealth(): Promise<SchedulerHealthResponse> {
    return this.json<SchedulerHealthResponse>("/api/v1/scheduler/health");
  }

  // --- Fase 4: observabilidade -----------------------------------------

  getObservabilitySummary(): Promise<ObservabilitySummaryResponse> {
    return this.json<ObservabilitySummaryResponse>(
      "/api/v1/observability/summary",
    );
  }

  listObservabilityTraces(options: {
    trace_id?: string;
    name?: string;
    status?: string;
    limit?: number;
  } = {}): Promise<ObservabilityTracesResponse> {
    const query = buildQuery({
      trace_id: options.trace_id,
      name: options.name,
      status: options.status,
      limit: options.limit,
    });
    return this.json<ObservabilityTracesResponse>(
      `/api/v1/observability/traces${query}`,
    );
  }

  getObservabilityTrace(
    traceId: string,
  ): Promise<ObservabilityTracesResponse> {
    return this.json<ObservabilityTracesResponse>(
      `/api/v1/observability/traces/${encodeURIComponent(traceId)}`,
    );
  }

  getObservabilityMetrics(): Promise<ObservabilityMetricsResponse> {
    return this.json<ObservabilityMetricsResponse>(
      "/api/v1/observability/metrics",
    );
  }
}

export { errorMessage };
