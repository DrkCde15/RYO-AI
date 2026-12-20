import { WORKSPACES } from "../navigation";
import type { Theme, Workspace } from "../types";
import { Icon } from "./icons";

interface SidebarProps {
  workspace: Workspace;
  onWorkspaceChange: (workspace: Workspace) => void;
  collapsed: boolean;
  theme: Theme;
  busy: boolean;
  onNewConversation: () => void;
  onToggleTheme: () => void;
  onOpenSettings: () => void;
  onOpenPalette: () => void;
}

const itemBase =
  "flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm transition-colors";

export function Sidebar({
  workspace,
  onWorkspaceChange,
  collapsed,
  theme,
  busy,
  onNewConversation,
  onToggleTheme,
  onOpenSettings,
  onOpenPalette,
}: SidebarProps) {
  return (
    <aside
      aria-label="Barra lateral"
      className={`flex shrink-0 flex-col border-r border-ryo-border bg-ryo-sidebar transition-[width] duration-200 ${
        collapsed ? "w-[64px]" : "w-60"
      }`}
    >
      <div className="flex h-14 items-center gap-2.5 px-3">
        <span
          aria-hidden="true"
          className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-gradient-to-br from-ryo-accent to-violet-400 text-sm font-extrabold text-ryo-on-accent"
        >
          R
        </span>
        {!collapsed && (
          <div className="min-w-0">
            <p className="m-0 truncate text-sm font-semibold tracking-wide">RYO</p>
            <p className="m-0 truncate text-[0.62rem] uppercase tracking-[0.18em] text-ryo-faint">
              Desktop
            </p>
          </div>
        )}
      </div>

      <div className="px-2.5 pb-2">
        <button
          type="button"
          onClick={onNewConversation}
          disabled={busy}
          aria-label={collapsed ? "Nova conversa" : undefined}
          title="Nova conversa"
          className={`${itemBase} justify-center border border-ryo-border bg-ryo-elevated font-medium text-ryo-text hover:border-ryo-border-strong hover:bg-ryo-hover disabled:cursor-not-allowed disabled:opacity-50 ${
            collapsed ? "px-2" : "justify-start"
          }`}
        >
          <Icon name="plus" />
          {!collapsed && <span>Nova conversa</span>}
        </button>
      </div>

      <nav
        aria-label="Navegação"
        className="flex flex-1 flex-col gap-0.5 overflow-y-auto px-2.5 py-1"
      >
        {WORKSPACES.map((item) => {
          const active = workspace === item.id;
          return (
            <button
              key={item.id}
              type="button"
              aria-pressed={active}
              title={`${item.label} (Ctrl/⌘ ${item.shortcut})`}
              onClick={() => onWorkspaceChange(item.id)}
              className={`${itemBase} ${
                active
                  ? "bg-ryo-hover font-medium text-ryo-text"
                  : "text-ryo-muted hover:bg-ryo-hover hover:text-ryo-text"
              } ${collapsed ? "justify-center px-2" : ""}`}
            >
              <Icon name={item.icon} />
              {collapsed ? (
                <span className="sr-only">{item.label}</span>
              ) : (
                <>
                  <span className="truncate">{item.label}</span>
                  {active && (
                    <span
                      aria-hidden="true"
                      className="ml-auto h-1.5 w-1.5 rounded-full bg-ryo-accent"
                    />
                  )}
                </>
              )}
            </button>
          );
        })}
      </nav>

      <div className="flex flex-col gap-0.5 border-t border-ryo-border p-2.5">
        <button
          type="button"
          onClick={onOpenPalette}
          title="Paleta de comandos (Ctrl/⌘ K)"
          aria-label={collapsed ? "Abrir paleta de comandos" : undefined}
          className={`${itemBase} text-ryo-muted hover:bg-ryo-hover hover:text-ryo-text ${
            collapsed ? "justify-center px-2" : ""
          }`}
        >
          <Icon name="command" />
          {!collapsed && (
            <>
              <span>Comandos</span>
              <kbd className="ml-auto rounded border border-ryo-border bg-ryo-bg px-1.5 py-0.5 font-mono text-[0.62rem] text-ryo-faint">
                ⌘K
              </kbd>
            </>
          )}
        </button>
        <button
          type="button"
          onClick={onToggleTheme}
          title={theme === "dark" ? "Ativar tema claro" : "Ativar tema escuro"}
          aria-label={theme === "dark" ? "Ativar tema claro" : "Ativar tema escuro"}
          className={`${itemBase} text-ryo-muted hover:bg-ryo-hover hover:text-ryo-text ${
            collapsed ? "justify-center px-2" : ""
          }`}
        >
          <Icon name={theme === "dark" ? "sun" : "moon"} />
          {!collapsed && (
            <span>Tema {theme === "dark" ? "claro" : "escuro"}</span>
          )}
        </button>
        <button
          type="button"
          onClick={onOpenSettings}
          title="Preferências e atalhos (Ctrl/⌘ ,)"
          aria-label={collapsed ? "Preferências e atalhos" : undefined}
          className={`${itemBase} text-ryo-muted hover:bg-ryo-hover hover:text-ryo-text ${
            collapsed ? "justify-center px-2" : ""
          }`}
        >
          <Icon name="settings" />
          {!collapsed && <span>Preferências</span>}
        </button>
      </div>
    </aside>
  );
}
