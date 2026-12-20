import {
  useEffect,
  useRef,
  useState,
} from "react";
import { Icon } from "./icons";

interface ApprovalModalProps {
  open: boolean;
  tool: string;
  args: Record<string, unknown>;
  timeoutSeconds?: number | null;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ApprovalModal({
  open,
  tool,
  args,
  timeoutSeconds,
  onConfirm,
  onCancel,
}: ApprovalModalProps) {
  const [countdown, setCountdown] = useState<number | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    if (!open) {
      if (timerRef.current) clearInterval(timerRef.current);
      setCountdown(null);
      return;
    }
    if (timeoutSeconds && timeoutSeconds > 0) {
      let remaining = timeoutSeconds;
      setCountdown(remaining);
      timerRef.current = setInterval(() => {
        remaining -= 1;
        setCountdown(remaining);
        if (remaining <= 0) {
          clearInterval(timerRef.current!);
          timerRef.current = null;
        }
      }, 1000);
    }
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [open, timeoutSeconds]);

  if (!open) return null;

  function handleKeyDown(event: globalThis.KeyboardEvent) {
    if (event.key === "Escape") {
      event.preventDefault();
      onCancel();
    }
    if (event.key === "Enter") {
      event.preventDefault();
      onConfirm();
    }
  }

  useEffect(() => {
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [handleKeyDown]);

  const argsJson = JSON.stringify(args, null, 2);
  const timeoutText = countdown != null
    ? ` (aprova automaticamente em ${countdown}s)`
    : "";

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 px-4 py-10 backdrop-blur-sm"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onCancel();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Aprovar execução de ferramenta"
        className="w-full max-w-md rounded-2xl border border-ryo-border-strong bg-ryo-elevated shadow-2xl"
      >
        <header className="flex items-start justify-between gap-4 border-b border-ryo-border px-5 py-4">
          <div>
            <h2 className="m-0 text-base font-semibold">Aprovar ferramenta</h2>
            <p className="m-0 mt-1 text-xs text-ryo-muted">
              O assistente quer executar a ferramenta {tool}. Confirme para continuar.
            </p>
          </div>
          <button
            type="button"
            onClick={onCancel}
            aria-label="Negar execução"
            className="cursor-pointer rounded-lg border border-ryo-border bg-ryo-bg p-1.5 text-ryo-muted hover:text-ryo-text"
          >
            <Icon name="x" />
          </button>
        </header>

        <div className="p-5 space-y-4">
          <section>
            <h3 className="m-0 text-xs font-semibold uppercase tracking-[0.14em] text-ryo-faint">
              Ferramenta
            </h3>
            <div className="mt-1 flex items-center gap-2 rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2">
              <Icon name="workflow" size={14} className="text-ryo-muted" />
              <span className="text-sm font-medium text-ryo-text">{tool}</span>
              {timeoutText && (
                <span className="ml-auto text-xs text-ryo-faint">{timeoutText}</span>
              )}
            </div>
          </section>

          <section>
            <h3 className="m-0 text-xs font-semibold uppercase tracking-[0.14em] text-ryo-faint">
              Parâmetros
            </h3>
            <div className="mt-1 rounded-lg border border-ryo-border bg-ryo-bg p-3 overflow-x-auto">
              <pre className="m-0 text-xs font-mono text-ryo-text whitespace-pre-wrap break-words">
                {argsJson}
              </pre>
            </div>
          </section>
        </div>

        <footer className="flex items-center justify-end gap-2 border-t border-ryo-border px-5 py-4">
          <button
            type="button"
            onClick={onCancel}
            className="cursor-pointer rounded-xl border border-ryo-border bg-transparent px-4 py-2 text-sm font-medium text-ryo-text hover:bg-ryo-hover transition-colors"
          >
            Negar
          </button>
          <button
            type="button"
            onClick={onConfirm}
            className="cursor-pointer rounded-xl border-0 bg-ryo-accent px-4 py-2 text-sm font-bold text-ryo-on-accent hover:brightness-110 transition-colors"
          >
            Aprovar
          </button>
        </footer>
      </div>
    </div>
  );
}
