import { useEffect } from "react";
import type { Theme } from "../types";
import { Icon } from "./icons";

interface SettingsDialogProps {
  open: boolean;
  theme: Theme;
  onThemeChange: (theme: Theme) => void;
  onClose: () => void;
}

const SHORTCUTS: Array<{ keys: string; label: string }> = [
  { keys: "Ctrl/⌘ K", label: "Abrir paleta de comandos" },
  { keys: "Ctrl/⌘ B", label: "Alternar barra lateral" },
  { keys: "Ctrl/⌘ ,", label: "Preferências e atalhos" },
  { keys: "Ctrl/⌘ 1…5", label: "Trocar de área de trabalho" },
  { keys: "Ctrl/⌘ Shift N", label: "Iniciar nova conversa" },
  { keys: "Enter", label: "Enviar mensagem ou executar comando" },
  { keys: "Shift Enter", label: "Quebrar linha no composer" },
  { keys: "Esc", label: "Fechar diálogos e menus" },
];

export function SettingsDialog({
  open,
  theme,
  onThemeChange,
  onClose,
}: SettingsDialogProps) {
  useEffect(() => {
    if (!open) return;
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/55 px-4 py-10 backdrop-blur-[2px]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Preferências e atalhos"
        className="w-full max-w-2xl rounded-2xl border border-ryo-border-strong bg-ryo-elevated shadow-2xl"
      >
        <header className="flex items-start justify-between gap-4 border-b border-ryo-border px-5 py-4">
          <div>
            <h2 className="m-0 text-base font-semibold">Preferências e atalhos</h2>
            <p className="m-0 mt-1 text-xs text-ryo-muted">
              Aparência e teclado do RYO Desktop.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Fechar preferências"
            className="cursor-pointer rounded-lg border border-ryo-border bg-ryo-bg p-1.5 text-ryo-muted hover:text-ryo-text"
          >
            <Icon name="x" />
          </button>
        </header>

        <div className="space-y-6 p-5">
          <section aria-labelledby="settings-theme-title">
            <h3
              id="settings-theme-title"
              className="m-0 text-xs font-semibold uppercase tracking-[0.14em] text-ryo-faint"
            >
              Aparência
            </h3>
            <p className="mt-1 mb-3 text-sm text-ryo-muted">
              Escolha entre o tema escuro e o tema claro. A preferência fica salva
              neste dispositivo.
            </p>
            <div className="flex flex-wrap gap-2">
              {(
                [
                  { id: "dark", label: "Escuro", icon: "moon" as const },
                  { id: "light", label: "Claro", icon: "sun" as const },
                ] as const
              ).map((option) => {
                const active = theme === option.id;
                return (
                  <button
                    key={option.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => onThemeChange(option.id)}
                    className={`flex cursor-pointer items-center gap-2 rounded-xl border px-3.5 py-2 text-sm transition-colors ${
                      active
                        ? "border-ryo-accent bg-ryo-bg font-medium text-ryo-text"
                        : "border-ryo-border text-ryo-muted hover:border-ryo-border-strong hover:text-ryo-text"
                    }`}
                  >
                    <Icon name={option.icon} />
                    {option.label}
                  </button>
                );
              })}
            </div>
          </section>

          <section aria-labelledby="settings-shortcuts-title">
            <h3
              id="settings-shortcuts-title"
              className="m-0 flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.14em] text-ryo-faint"
            >
              <Icon name="keyboard" size={14} />
              Atalhos de teclado
            </h3>
            <dl className="mt-3 grid gap-2 sm:grid-cols-2">
              {SHORTCUTS.map((item) => (
                <div
                  key={item.keys}
                  className="flex items-center justify-between gap-3 rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2"
                >
                  <dt className="m-0 text-xs text-ryo-muted">{item.label}</dt>
                  <dd className="m-0 shrink-0">
                    <kbd className="rounded border border-ryo-border bg-ryo-elevated px-1.5 py-0.5 font-mono text-[0.65rem] text-ryo-text">
                      {item.keys}
                    </kbd>
                  </dd>
                </div>
              ))}
            </dl>
          </section>

          <section
            aria-labelledby="settings-about-title"
            className="rounded-xl border border-ryo-border bg-ryo-bg px-4 py-3"
          >
            <h3
              id="settings-about-title"
              className="m-0 text-xs font-semibold uppercase tracking-[0.14em] text-ryo-faint"
            >
              Sobre
            </h3>
            <p className="mt-1.5 mb-0 text-xs leading-relaxed text-ryo-muted">
              RYO Desktop usa Tauri (Rust) com WebView nativa e um sidecar Python
              local em <span className="font-mono">127.0.0.1</span>. Aprovações de
              ferramentas sensíveis usam o diálogo nativo do sistema.
            </p>
          </section>
        </div>
      </div>
    </div>
  );
}
