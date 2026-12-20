export interface SlashCommand {
  id: string;
  command: string;
  label: string;
  description: string;
}

export const SLASH_COMMANDS: SlashCommand[] = [
  {
    id: "chat",
    command: "/chat",
    label: "Modo Chat",
    description: "Conversar com o assistente",
  },
  {
    id: "agent",
    command: "/agent",
    label: "Modo Agente",
    description: "Delegar uma tarefa ao agente",
  },
  {
    id: "new",
    command: "/new",
    label: "Nova conversa",
    description: "Limpar a conversa atual",
  },
  {
    id: "workflows",
    command: "/workflows",
    label: "Workflows",
    description: "Abrir o construtor de workflows",
  },
  {
    id: "marketplace",
    command: "/marketplace",
    label: "Marketplace",
    description: "Abrir o catálogo de plugins",
  },
  {
    id: "scheduler",
    command: "/scheduler",
    label: "Agendador",
    description: "Abrir os jobs agendados",
  },
  {
    id: "observability",
    command: "/observability",
    label: "Observabilidade",
    description: "Abrir traces e métricas",
  },
  {
    id: "settings",
    command: "/settings",
    label: "Preferências",
    description: "Abrir preferências e atalhos",
  },
  {
    id: "theme",
    command: "/theme",
    label: "Alternar tema",
    description: "Trocar entre tema claro e escuro",
  },
];
