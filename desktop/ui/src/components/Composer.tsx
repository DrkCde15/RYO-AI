import {
  useEffect,
  useState,
  type KeyboardEvent,
  type RefObject,
} from "react";
import { SLASH_COMMANDS, type SlashCommand } from "../slashCommands";
import type { Mode } from "../types";

interface ComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onCommand: (commandId: string) => boolean;
  busy: boolean;
  mode: Mode;
  textareaRef: RefObject<HTMLTextAreaElement | null>;
}

const PLACEHOLDERS: Record<Mode, string> = {
  chat: "Digite sua mensagem… (Enter envia, Shift+Enter quebra linha)",
  agent:
    "Descreva a tarefa para o agente… (tools sensíveis pedem aprovação nativa)",
};

export function Composer({
  value,
  onChange,
  onSend,
  onCommand,
  busy,
  mode,
  textareaRef,
}: ComposerProps) {
  const [slashIndex, setSlashIndex] = useState(0);
  const [slashDismissed, setSlashDismissed] = useState(false);

  const slashMatch = /^\/([a-zA-Z-]*)$/.exec(value);
  const slashQuery = slashMatch ? slashMatch[1].toLowerCase() : null;
  const slashOptions =
    slashQuery === null || slashDismissed
      ? []
      : SLASH_COMMANDS.filter(
          (item) =>
            item.command.slice(1).startsWith(slashQuery) ||
            item.label.toLowerCase().includes(slashQuery),
        );

  useEffect(() => {
    setSlashIndex(0);
  }, [slashQuery]);

  useEffect(() => {
    if (slashOptions.length === 0) return;
    if (slashIndex >= slashOptions.length) {
      setSlashIndex(slashOptions.length - 1);
    }
  }, [slashIndex, slashOptions.length]);

  function updateValue(next: string) {
    setSlashDismissed(false);
    onChange(next);
  }

  function executeSlash(command: SlashCommand) {
    const handled = onCommand(command.id);
    onChange(handled ? "" : command.command);
    setSlashDismissed(true);
    setSlashIndex(0);
    textareaRef.current?.focus();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (slashOptions.length > 0) {
      const currentIndex = Math.min(slashIndex, slashOptions.length - 1);
      if (event.key === "ArrowDown") {
        event.preventDefault();
        setSlashIndex((currentIndex + 1) % slashOptions.length);
        return;
      }
      if (event.key === "ArrowUp") {
        event.preventDefault();
        setSlashIndex(
          (currentIndex - 1 + slashOptions.length) % slashOptions.length,
        );
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        setSlashDismissed(true);
        return;
      }
      if (event.key === "Tab") {
        event.preventDefault();
        onChange(slashOptions[currentIndex].command);
        return;
      }
      if (
        event.key === "Enter" &&
        !event.shiftKey &&
        !event.nativeEvent.isComposing
      ) {
        event.preventDefault();
        executeSlash(slashOptions[currentIndex]);
        return;
      }
    }

    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing
    ) {
      event.preventDefault();
      onSend();
    }
  }

  return (
    <footer className="border-t border-ryo-border bg-ryo-bg px-5 pt-3 pb-4">
      <div className="mx-auto flex max-w-4xl flex-col gap-2">
        {slashOptions.length > 0 && (
          <div
            id="slash-command-menu"
            role="listbox"
            aria-label="Comandos slash"
            className="max-h-64 overflow-y-auto rounded-xl border border-ryo-border-strong bg-ryo-elevated p-1.5 shadow-xl"
          >
            {slashOptions.map((option, index) => {
              const active = index === Math.min(slashIndex, slashOptions.length - 1);
              return (
                <button
                  key={option.id}
                  type="button"
                  role="option"
                  aria-selected={active}
                  onMouseEnter={() => setSlashIndex(index)}
                  onClick={() => executeSlash(option)}
                  className={`flex w-full cursor-pointer items-center gap-3 rounded-lg px-2.5 py-2 text-left text-sm transition-colors ${
                    active
                      ? "bg-ryo-hover text-ryo-text"
                      : "text-ryo-muted hover:bg-ryo-hover hover:text-ryo-text"
                  }`}
                >
                  <span className="w-24 shrink-0 font-mono text-xs text-ryo-accent">
                    {option.command}
                  </span>
                  <span className="min-w-0 flex-1 truncate">{option.label}</span>
                  <span className="hidden truncate text-xs text-ryo-faint md:inline">
                    {option.description}
                  </span>
                </button>
              );
            })}
          </div>
        )}

        <div className="rounded-2xl border border-ryo-border bg-ryo-elevated shadow-sm transition-colors focus-within:border-ryo-accent">
          <textarea
            ref={textareaRef}
            aria-label="Mensagem"
            aria-controls={slashOptions.length > 0 ? "slash-command-menu" : undefined}
            aria-expanded={slashOptions.length > 0}
            rows={2}
            value={value}
            onChange={(event) => updateValue(event.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={PLACEHOLDERS[mode]}
            className="block w-full resize-none border-0 bg-transparent px-4 pt-3.5 pb-2 text-[0.92rem] text-ryo-text outline-none placeholder:text-ryo-faint"
          />
          <div className="flex items-center justify-between gap-2 px-3 pb-2.5">
            <div className="flex items-center gap-2 text-[0.7rem] text-ryo-muted">
              <span className="rounded-md border border-ryo-border bg-ryo-bg px-1.5 py-0.5 font-medium text-ryo-text">
                {mode === "chat" ? "Chat" : "Agente"}
              </span>
              <span className="hidden sm:inline">
                Digite <kbd className="font-mono">/</kbd> para comandos
              </span>
            </div>
            <button
              type="button"
              onClick={onSend}
              className="cursor-pointer rounded-xl border-0 bg-ryo-accent px-4 py-2 text-sm font-bold text-ryo-on-accent hover:brightness-110"
            >
              {busy ? "Parar" : "Enviar"}
            </button>
          </div>
        </div>
      </div>
    </footer>
  );
}
