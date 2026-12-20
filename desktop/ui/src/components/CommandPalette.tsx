import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { Icon, type IconName } from "./icons";

export interface CommandItem {
  id: string;
  label: string;
  hint?: string;
  section: string;
  keywords?: string[];
  icon?: IconName;
  shortcut?: string;
  run: () => void;
}

interface CommandPaletteProps {
  open: boolean;
  commands: CommandItem[];
  onClose: () => void;
}

function matches(command: CommandItem, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  const haystack = [
    command.label,
    command.hint ?? "",
    command.section,
    ...(command.keywords ?? []),
  ]
    .join(" ")
    .toLowerCase();
  return needle
    .split(/\s+/)
    .every((token) => haystack.includes(token));
}

export function CommandPalette({
  open,
  commands,
  onClose,
}: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  const filtered = useMemo(
    () => commands.filter((command) => matches(command, query)),
    [commands, query],
  );

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setActiveIndex(0);
    const timer = window.setTimeout(() => inputRef.current?.focus(), 0);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  useEffect(() => {
    if (activeIndex >= filtered.length) {
      setActiveIndex(Math.max(0, filtered.length - 1));
    }
  }, [activeIndex, filtered.length]);

  if (!open) return null;

  function runCommand(command: CommandItem) {
    onClose();
    command.run();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex((current) => (current + 1) % filtered.length);
      }
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex(
          (current) => (current - 1 + filtered.length) % filtered.length,
        );
      }
    } else if (event.key === "Enter") {
      event.preventDefault();
      const command = filtered[activeIndex];
      if (command) runCommand(command);
    } else if (event.key === "Escape") {
      event.preventDefault();
      onClose();
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/55 px-4 pt-[12vh] backdrop-blur-[2px]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Paleta de comandos"
        className="w-full max-w-xl overflow-hidden rounded-2xl border border-ryo-border-strong bg-ryo-elevated shadow-2xl"
      >
        <div className="flex items-center gap-2.5 border-b border-ryo-border px-4 py-3">
          <Icon name="search" className="shrink-0 text-ryo-muted" />
          <input
            ref={inputRef}
            type="text"
            aria-label="Buscar comandos"
            placeholder="Digite um comando ou destino…"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={handleKeyDown}
            className="min-w-0 flex-1 border-0 bg-transparent text-sm text-ryo-text outline-none placeholder:text-ryo-faint"
          />
          <kbd className="rounded border border-ryo-border bg-ryo-bg px-1.5 py-0.5 font-mono text-[0.62rem] text-ryo-faint">
            esc
          </kbd>
        </div>

        <div className="max-h-[52vh] overflow-y-auto p-2">
          {filtered.length === 0 ? (
            <p className="px-3 py-6 text-center text-sm text-ryo-muted">
              Nenhum comando encontrado.
            </p>
          ) : (
            <ul role="listbox" aria-label="Comandos" className="m-0 list-none p-0">
              {filtered.map((command, index) => {
                const active = index === activeIndex;
                const showSection =
                  index === 0 ||
                  filtered[index - 1]?.section !== command.section;
                return (
                  <li key={command.id} className="m-0 p-0">
                    {showSection && (
                      <div className="px-2.5 pt-2 pb-1 text-[0.65rem] font-semibold uppercase tracking-[0.14em] text-ryo-faint">
                        {command.section}
                      </div>
                    )}
                    <button
                      type="button"
                      role="option"
                      aria-selected={active}
                      onMouseEnter={() => setActiveIndex(index)}
                      onClick={() => runCommand(command)}
                      className={`flex w-full cursor-pointer items-center gap-3 rounded-lg px-2.5 py-2 text-left text-sm transition-colors ${
                        active
                          ? "bg-ryo-hover text-ryo-text"
                          : "text-ryo-muted hover:bg-ryo-hover hover:text-ryo-text"
                      }`}
                    >
                      {command.icon && (
                        <Icon
                          name={command.icon}
                          className="shrink-0 text-ryo-muted"
                        />
                      )}
                      <span className="min-w-0 flex-1">
                        <span className="block truncate">{command.label}</span>
                        {command.hint && (
                          <span className="block truncate text-xs text-ryo-faint">
                            {command.hint}
                          </span>
                        )}
                      </span>
                      {command.shortcut && (
                        <kbd className="shrink-0 rounded border border-ryo-border bg-ryo-bg px-1.5 py-0.5 font-mono text-[0.62rem] text-ryo-faint">
                          {command.shortcut}
                        </kbd>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className="flex items-center gap-4 border-t border-ryo-border px-4 py-2 text-[0.65rem] text-ryo-faint">
          <span>↑↓ navegar</span>
          <span>↵ selecionar</span>
          <span>esc fechar</span>
        </div>
      </div>
    </div>
  );
}
