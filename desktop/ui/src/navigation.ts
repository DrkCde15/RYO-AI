import type { Workspace } from "./types";
import type { IconName } from "./components/icons";

export interface WorkspaceMeta {
  id: Workspace;
  label: string;
  description: string;
  icon: IconName;
  shortcut: string;
}

export const WORKSPACES: WorkspaceMeta[] = [
  {
    id: "chat",
    label: "Conversa",
    description: "Converse ou delegue tarefas ao agente",
    icon: "message",
    shortcut: "1",
  },
  {
    id: "workflows",
    label: "Workflows",
    description: "Monte e execute fluxos de trabalho",
    icon: "workflow",
    shortcut: "2",
  },
  {
    id: "marketplace",
    label: "Marketplace",
    description: "Instale e gerencie plugins",
    icon: "store",
    shortcut: "3",
  },
  {
    id: "scheduler",
    label: "Agendador",
    description: "Automatize execuções recorrentes",
    icon: "calendar",
    shortcut: "4",
  },
  {
    id: "observability",
    label: "Observabilidade",
    description: "Acompanhe traces e métricas",
    icon: "activity",
    shortcut: "5",
  },
];

export function workspaceMeta(workspace: Workspace): WorkspaceMeta {
  return WORKSPACES.find((item) => item.id === workspace) ?? WORKSPACES[0];
}
