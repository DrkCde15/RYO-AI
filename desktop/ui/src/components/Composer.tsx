import {
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type RefObject,
} from "react";
import { FILE_INPUT_ACCEPT, formatFileSize } from "../attachments";
import {
  getTauriInvoke,
  selectFiles,
  selectedFileToFile,
  type SelectedAttachmentFile,
} from "../desktop/bridge";
import { SLASH_COMMANDS, type SlashCommand } from "../slashCommands";
import type { Mode, PendingAttachment } from "../types";
import { Icon } from "./icons";

interface ComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onCommand: (commandId: string) => boolean;
  busy: boolean;
  mode: Mode;
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  attachments: PendingAttachment[];
  onAddFiles: (files: File[]) => void;
  onAddNativeFiles?: (files: SelectedAttachmentFile[]) => void;
  onRemoveAttachment: (localId: string) => void;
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
  attachments,
  onAddFiles,
  onAddNativeFiles,
  onRemoveAttachment,
}: ComposerProps) {
  const [slashIndex, setSlashIndex] = useState(0);
  const [slashDismissed, setSlashDismissed] = useState(false);
  const [pickingFiles, setPickingFiles] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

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

  const uploading = attachments.some((item) => item.status === "uploading");
  const hasErrors = attachments.some((item) => item.status === "error");
  const hasReady = attachments.some((item) => item.status === "ready");
  const blocked = uploading || hasErrors;
  const canSend = value.trim().length > 0 || hasReady;
  const sendDisabled = !busy && (blocked || !canSend);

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

  async function handleAttachClick() {
    if (pickingFiles) return;
    const invoke = getTauriInvoke();
    if (!invoke) {
      fileInputRef.current?.click();
      return;
    }

    setPickingFiles(true);
    try {
      const picked = await selectFiles(invoke);
      if (picked.length === 0) return;
      if (onAddNativeFiles) {
        onAddNativeFiles(picked);
        return;
      }
      const validFiles = picked
        .filter((item) => !item.error)
        .map((item) => selectedFileToFile(item));
      if (validFiles.length > 0) {
        onAddFiles(validFiles);
      }
    } catch (err) {
      const message =
        err instanceof Error ? err.message : "Falha ao abrir seletor de arquivos.";
      if (onAddNativeFiles) {
        onAddNativeFiles([
          {
            name: "seletor",
            size: 0,
            mime_type: "application/octet-stream",
            data_base64: "",
            error: message,
          },
        ]);
      } else {
        console.error("Falha ao selecionar arquivos:", err);
      }
    } finally {
      setPickingFiles(false);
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
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept={FILE_INPUT_ACCEPT}
            aria-label="Selecionar arquivos"
            className="hidden"
            onChange={(event) => {
              const files = Array.from(event.target.files ?? []);
              if (files.length > 0) onAddFiles(files);
              event.target.value = "";
            }}
          />

          {attachments.length > 0 && (
            <div
              role="list"
              aria-label="Anexos"
              className="flex flex-wrap gap-2 px-3 pt-3"
            >
              {attachments.map((item) => (
                <div
                  key={item.localId}
                  role="listitem"
                  className={`flex max-w-full items-center gap-2 rounded-xl border px-2 py-1.5 ${
                    item.status === "error"
                      ? "border-red-800 bg-[#2a1215]"
                      : "border-ryo-border bg-ryo-bg"
                  }`}
                >
                  {item.previewUrl ? (
                    <img
                      src={item.previewUrl}
                      alt={`Prévia de ${item.name}`}
                      className="h-8 w-8 shrink-0 rounded-md object-cover"
                    />
                  ) : (
                    <span className="grid h-8 w-8 shrink-0 place-items-center rounded-md border border-ryo-border bg-ryo-elevated text-ryo-muted">
                      <Icon name={item.kind === "image" ? "image" : "file"} size={14} />
                    </span>
                  )}
                  <div className="min-w-0">
                    <p className="m-0 max-w-[11rem] truncate text-xs font-medium text-ryo-text">
                      {item.name}
                    </p>
                    <p
                      title={item.error}
                      className={`m-0 max-w-[11rem] truncate text-[0.68rem] ${
                        item.status === "error"
                          ? "text-red-300"
                          : "text-ryo-muted"
                      }`}
                    >
                      {item.status === "uploading" && (
                        <>
                          <span>
                            {`Enviando… ${typeof item.progress === "number" ? `${item.progress}%` : ""} · ${formatFileSize(item.size)}`}
                          </span>
                          <span
                            role="progressbar"
                            aria-label={`Progresso de ${item.name}`}
                            aria-valuenow={item.progress ?? 35}
                            aria-valuemin={0}
                            aria-valuemax={100}
                            className="mt-1 block h-1 w-full overflow-hidden rounded-full bg-ryo-border"
                          >
                            <span
                              className="block h-full rounded-full bg-ryo-accent transition-all duration-200"
                              style={{ width: `${item.progress ?? 35}%` }}
                            />
                          </span>
                        </>
                      )}
                      {item.status === "ready" &&
                        `${formatFileSize(item.size)} · pronto`}
                      {item.status === "error" &&
                        (item.error || "Falha no upload")}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => onRemoveAttachment(item.localId)}
                    aria-label={`Remover anexo ${item.name}`}
                    title="Remover anexo"
                    className="ml-1 grid h-6 w-6 shrink-0 cursor-pointer place-items-center rounded-md border-0 bg-transparent text-ryo-muted hover:bg-ryo-hover hover:text-ryo-text"
                  >
                    <Icon name="x" size={13} />
                  </button>
                </div>
              ))}
            </div>
          )}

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
              <button
                type="button"
                onClick={() => {
                  void handleAttachClick();
                }}
                disabled={pickingFiles}
                aria-busy={pickingFiles}
                aria-label="Anexar arquivos ou imagens"
                title="Anexar arquivos ou imagens"
                className="grid h-7 w-7 cursor-pointer place-items-center rounded-lg border border-ryo-border bg-ryo-bg text-ryo-muted transition-colors hover:border-ryo-border-strong hover:text-ryo-text disabled:cursor-wait disabled:opacity-60"
              >
                <Icon name="plus" size={16} />
              </button>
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
              disabled={sendDisabled}
              className={`rounded-xl border-0 bg-ryo-accent px-4 py-2 text-sm font-bold text-ryo-on-accent ${
                sendDisabled
                  ? "cursor-not-allowed opacity-50"
                  : "cursor-pointer hover:brightness-110"
              }`}
            >
              {busy ? "Parar" : "Enviar"}
            </button>
          </div>
        </div>
      </div>
    </footer>
  );
}
