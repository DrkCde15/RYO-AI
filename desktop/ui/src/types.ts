export type Mode = "chat" | "agent";

export type Theme = "dark" | "light";

export type Workspace =
  | "chat"
  | "workflows"
  | "marketplace"
  | "scheduler"
  | "observability";

export type MessageRole = "user" | "assistant" | "system" | "error";

export interface MessageAttachment {
  name: string;
  kind: "document" | "image";
}

export interface Message {
  id: number;
  role: MessageRole;
  content: string;
  attachments?: MessageAttachment[];
}

export interface PendingAttachment {
  localId: string;
  name: string;
  size: number;
  kind: "document" | "image";
  mimeType: string;
  status: "uploading" | "ready" | "error";
  progress?: number;
  attachmentId?: string;
  error?: string;
  previewUrl?: string;
}

export type StatusKind = "connecting" | "ok" | "error";

export interface Status {
  text: string;
  kind: StatusKind;
}

export type AuthPhase = "booting" | "ready" | "unauthenticated" | "offline";
