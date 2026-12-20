import type { Mode, Status, Workspace } from "../types";

interface TopBarProps {
  status: Status;
  workspace: Workspace;
  onWorkspaceChange: (workspace: Workspace) => void;
  mode: Mode;
  onModeChange: (mode: Mode) => void;
}

const STATUS_COLOR: Record<Status["kind"], string> = {
  connecting: "text-ryo-muted",
  ok: "text-emerald-400",
  error: "text-red-400",
};

const WORKSPACES: Array<{ id: Workspace; label: string }> = [
  { id: "chat", label: "Conversa" },
  { id: "workflows", label: "Workflows" },
  { id: "marketplace", label: "Marketplace" },
  { id: "scheduler", label: "Agendador" },
  { id: "observability", label: "Observabilidade" },
];

export function TopBar({
  status,
  workspace,
  onWorkspaceChange,
  mode,
  onModeChange,
}: TopBarProps) {
  const modeButton = (value: Mode, label: string) => {
    const active = mode === value;
    return (
      <button
        type="button"
        aria-pressed={active}
        onClick={() => onModeChange(value)}
        className={`cursor-pointer rounded-full px-3.5 py-1.5 text-xs transition-colors ${
          active
            ? "bg-ryo-accent font-semibold text-[#0b1020]"
            : "text-ryo-muted hover:text-ryo-text"
        }`}
      >
        {label}
      </button>
    );
  };

  return (
    <header className="flex flex-wrap items-center justify-between gap-4 border-b border-ryo-border bg-ryo-elevated px-5 py-3">
      <div className="flex items-center gap-3">
        <span
          aria-hidden="true"
          className="grid h-9 w-9 place-items-center rounded-[10px] bg-gradient-to-br from-ryo-accent to-violet-400 text-lg font-extrabold text-[#0b1020]"
        >
          R
        </span>
        <div>
          <h1 className="m-0 text-base font-semibold tracking-wide">RYO</h1>
          <p
            id="status"
            role="status"
            className={`mt-0.5 text-xs ${STATUS_COLOR[status.kind]}`}
          >
            {status.text}
          </p>
        </div>
      </div>

      <nav
        aria-label="Navegação"
        className="order-3 flex w-full flex-wrap items-center gap-1 md:order-none md:w-auto"
      >
        {WORKSPACES.map((item) => {
          const active = workspace === item.id;
          return (
            <button
              key={item.id}
              type="button"
              aria-pressed={active}
              onClick={() => onWorkspaceChange(item.id)}
              className={`cursor-pointer rounded-full border px-3 py-1.5 text-xs transition-colors ${
                active
                  ? "border-ryo-accent bg-ryo-bg font-semibold text-ryo-accent"
                  : "border-transparent text-ryo-muted hover:border-ryo-border hover:text-ryo-text"
              }`}
            >
              {item.label}
            </button>
          );
        })}
      </nav>

      {workspace === "chat" && (
        <div
          role="group"
          aria-label="Modo"
          className="inline-flex rounded-full border border-ryo-border bg-ryo-bg p-1"
        >
          {modeButton("chat", "Chat")}
          {modeButton("agent", "Agente")}
        </div>
      )}
    </header>
  );
}
