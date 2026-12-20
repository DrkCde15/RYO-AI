import { workspaceMeta } from "../navigation";
import type { Mode, Status, Workspace } from "../types";
import { Icon } from "./icons";

interface TopBarProps {
  status: Status;
  workspace: Workspace;
  mode: Mode;
  onModeChange: (mode: Mode) => void;
  onOpenPalette: () => void;
  sidebarCollapsed: boolean;
  onToggleSidebar: () => void;
}

const STATUS_COLOR: Record<Status["kind"], string> = {
  connecting: "text-ryo-muted",
  ok: "text-emerald-400",
  error: "text-red-400",
};

const STATUS_DOT: Record<Status["kind"], string> = {
  connecting: "bg-ryo-faint",
  ok: "bg-emerald-400",
  error: "bg-red-400",
};

export function TopBar({
  status,
  workspace,
  mode,
  onModeChange,
  onOpenPalette,
  sidebarCollapsed,
  onToggleSidebar,
}: TopBarProps) {
  const meta = workspaceMeta(workspace);

  const modeButton = (value: Mode, label: string) => {
    const active = mode === value;
    return (
      <button
        type="button"
        aria-pressed={active}
        onClick={() => onModeChange(value)}
        className={`cursor-pointer rounded-md px-3 py-1 text-xs transition-colors ${
          active
            ? "bg-ryo-accent font-semibold text-ryo-on-accent"
            : "text-ryo-muted hover:text-ryo-text"
        }`}
      >
        {label}
      </button>
    );
  };

  return (
    <header className="flex min-h-14 flex-wrap items-center justify-between gap-3 border-b border-ryo-border bg-ryo-bg px-4 py-2.5">
      <div className="flex min-w-0 items-center gap-3">
        <button
          type="button"
          onClick={onToggleSidebar}
          aria-label={
            sidebarCollapsed
              ? "Expandir barra lateral"
              : "Recolher barra lateral"
          }
          aria-expanded={!sidebarCollapsed}
          title={sidebarCollapsed ? "Expandir barra lateral" : "Recolher barra lateral"}
          className="cursor-pointer rounded-lg border border-transparent p-1.5 text-ryo-muted hover:border-ryo-border hover:bg-ryo-hover hover:text-ryo-text"
        >
          <Icon name="panel-left" />
        </button>
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <p className="m-0 truncate text-sm font-semibold">{meta.label}</p>
            {workspace === "chat" && (
              <span className="rounded-full border border-ryo-border px-2 py-0.5 text-[0.62rem] uppercase tracking-wider text-ryo-muted">
                {mode === "chat" ? "Chat" : "Agente"}
              </span>
            )}
          </div>
          <p className="m-0 truncate text-xs text-ryo-muted">
            {meta.description}
          </p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={onOpenPalette}
          aria-label="Abrir paleta de comandos"
          title="Paleta de comandos (Ctrl/⌘ K)"
          className="flex cursor-pointer items-center gap-2 rounded-lg border border-ryo-border bg-ryo-elevated px-2.5 py-1.5 text-xs text-ryo-muted transition-colors hover:border-ryo-border-strong hover:text-ryo-text"
        >
          <Icon name="search" size={14} />
          <span className="hidden sm:inline">Buscar comandos…</span>
          <kbd className="rounded border border-ryo-border bg-ryo-bg px-1.5 py-0.5 font-mono text-[0.62rem] text-ryo-faint">
            ⌘K
          </kbd>
        </button>

        {workspace === "chat" && (
          <div
            role="group"
            aria-label="Modo"
            className="inline-flex rounded-lg border border-ryo-border bg-ryo-elevated p-0.5"
          >
            {modeButton("chat", "Chat")}
            {modeButton("agent", "Agente")}
          </div>
        )}

        <div className="flex items-center gap-2 rounded-lg border border-ryo-border bg-ryo-elevated px-2.5 py-1.5">
          <span
            aria-hidden="true"
            className={`h-1.5 w-1.5 shrink-0 rounded-full ${STATUS_DOT[status.kind]}`}
          />
          <p
            id="status"
            role="status"
            className={`m-0 max-w-[15rem] truncate text-xs ${STATUS_COLOR[status.kind]}`}
          >
            {status.text}
          </p>
        </div>
      </div>
    </header>
  );
}
