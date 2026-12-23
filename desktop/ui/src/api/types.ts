import type { components } from "./schema";

export type Schema = components["schemas"];

export type LoginRequest = Schema["LoginRequest"];
export type RegisterRequest = Schema["RegisterRequest"];
export type TokenResponse = Schema["TokenResponse"];
export type RegisterResponse = Schema["RegisterResponse"];
export type UserInfo = Schema["UserInfo"];

export type ChatMessageIn = Schema["ChatMessageIn"];
export type ChatRequest = Schema["ChatRequest"];
/** `temperature` tem default no backend (0.4); o payload da UI pode omiti-lo. */
export type ChatRequestPayload = Omit<ChatRequest, "temperature"> & {
  temperature?: number;
};

export type AttachmentResponse = Schema["AttachmentResponse"];

export type AgentRequest = Schema["AgentRequest"];
export type ApprovalDecision = Schema["ApprovalDecision"];
export type ApprovalResponse = Schema["ApprovalResponse"];
export type ErrorResponse = Schema["ErrorResponse"];

export type ChatStreamStartEvent = Schema["ChatStreamStartEvent"];
export type ChatStreamTokenEvent = Schema["ChatStreamTokenEvent"];
export type ChatStreamDoneEvent = Schema["ChatStreamDoneEvent"];
export type AgentStreamStartEvent = Schema["AgentStreamStartEvent"];
export type AgentApprovalRequestEvent = Schema["AgentApprovalRequestEvent"];
export type AgentStreamDoneEvent = Schema["AgentStreamDoneEvent"];
export type StreamErrorEvent = Schema["StreamErrorEvent"];

export type SupervisorRequest = Schema["SupervisorRequest"];
export type SupervisorSubtaskInfo = Schema["SupervisorSubtaskInfo"];
export type SupervisorStreamStartEvent = Schema["SupervisorStreamStartEvent"];
export type SupervisorStreamDoneEvent = Schema["SupervisorStreamDoneEvent"];

export type MessageResponse = Schema["MessageResponse"];

export type PluginCatalogEntry = Schema["PluginCatalogEntry"];
export type PluginInstallRequest = Schema["PluginInstallRequest"];
export type PluginInstallationResponse = Schema["PluginInstallationResponse"];

export type WorkflowStepPosition = Schema["WorkflowStepPosition"];
export type WorkflowStepDefinition = Schema["WorkflowStepDefinition"];
export type WorkflowCreateRequest = Schema["WorkflowCreateRequest"];
export type WorkflowUpdateRequest = Schema["WorkflowUpdateRequest"];
export type WorkflowValidateRequest = Schema["WorkflowValidateRequest"];
export type WorkflowValidationIssue = Schema["WorkflowValidationIssue"];
export type WorkflowValidationResponse = Schema["WorkflowValidationResponse"];
export type WorkflowResponse = Schema["WorkflowResponse"];
export type WorkflowStepRunResult = Schema["WorkflowStepRunResult"];
export type WorkflowRunResponse = Schema["WorkflowRunResponse"];

export type SchedulerJobCreateRequest = Schema["SchedulerJobCreateRequest"];
export type SchedulerJobUpdateRequest = Schema["SchedulerJobUpdateRequest"];
export type SchedulerJobResponse = Schema["SchedulerJobResponse"];
export type SchedulerJobRunResponse = Schema["SchedulerJobRunResponse"];
export type SchedulerHealthResponse = Schema["SchedulerHealthResponse"];

export type ObservabilitySummaryResponse = Schema["ObservabilitySummaryResponse"];
export type ObservabilitySpanResponse = Schema["ObservabilitySpanResponse"];
export type ObservabilityTracesResponse = Schema["ObservabilityTracesResponse"];
export type ObservabilityMetricResponse = Schema["ObservabilityMetricResponse"];
export type ObservabilityMetricsResponse = Schema["ObservabilityMetricsResponse"];

export interface ChatEventMap {
  start: ChatStreamStartEvent;
  token: ChatStreamTokenEvent;
  done: ChatStreamDoneEvent;
  error: StreamErrorEvent;
}

export interface AgentEventMap {
  start: AgentStreamStartEvent;
  approval_request: AgentApprovalRequestEvent;
  done: AgentStreamDoneEvent;
  error: StreamErrorEvent;
}

export interface SupervisorEventMap {
  start: SupervisorStreamStartEvent;
  approval_request: AgentApprovalRequestEvent;
  done: SupervisorStreamDoneEvent;
  error: StreamErrorEvent;
}

export type EventHandlers<Events> = {
  [K in keyof Events]?: (data: Events[K]) => void | Promise<void>;
};

export type AIProviderOption = Schema["AIProviderOption"];
export type AISettingsStatus = Schema["AISettingsStatus"];
export type AISettingsResponse = Schema["AISettingsResponse"];
export type AISettingsUpdateRequest = Schema["AISettingsUpdateRequest"];
