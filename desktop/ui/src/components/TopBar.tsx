import type { Mode, Status } from "../types";

interface TopBarProps {
  status: Status;
  mode: Mode;
  onModeChange: (mode: Mode) => void;
}

const STATUS_COLOR: Record<Status["kind"], string> = {
  connecting: "text-ryo-muted",
  ok: "text-emerald-400",
  error: "text-red-400",
};

export function TopBar({ status, mode, onModeChange }: TopBarProps) {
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
    <header className="flex items-center justify-between gap-4 border-b border-ryo-border bg-ryo-elevated px-5 py-3">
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

      <div
        role="group"
        aria-label="Modo"
        className="inline-flex rounded-full border border-ryo-border bg-ryo-bg p-1"
      >
        {modeButton("chat", "Chat")}
        {modeButton("agent", "Agente")}
      </div>
    </header>
  );
}
