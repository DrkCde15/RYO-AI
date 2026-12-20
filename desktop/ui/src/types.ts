export type Mode = "chat" | "agent";

export type Theme = "dark" | "light";

export type Workspace =
  | "chat"
  | "workflows"
  | "marketplace"
  | "scheduler"
  | "observability";

export type MessageRole = "user" | "assistant" | "system" | "error";

export interface Message {
  id: number;
  role: MessageRole;
  content: string;
}

export type StatusKind = "connecting" | "ok" | "error";

export interface Status {
  text: string;
  kind: StatusKind;
}

export type AuthPhase = "booting" | "ready" | "unauthenticated" | "offline";
