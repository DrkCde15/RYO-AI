import { Icon } from "./icons";

interface TypingIndicatorProps {
  busy?: boolean;
}

export function TypingIndicator({ busy = true }: TypingIndicatorProps) {
  if (!busy) return null;

  return (
    <div
      role="status"
      aria-label="Assistente está digitando…"
      className="flex items-center gap-1 px-4 py-3 text-xs text-ryo-faint"
    >
      <span
        aria-hidden="true"
        className="w-1.5 h-1.5 rounded-full bg-ryo-accent animate-bounce"
        style={{ animationDelay: "0ms", animationDuration: "1.4s" }}
      />
      <span
        aria-hidden="true"
        className="w-1.5 h-1.5 rounded-full bg-ryo-accent animate-bounce"
        style={{ animationDelay: "200ms", animationDuration: "1.4s" }}
      />
      <span
        aria-hidden="true"
        className="w-1.5 h-1.5 rounded-full bg-ryo-accent animate-bounce"
        style={{ animationDelay: "400ms", animationDuration: "1.4s" }}
      />
      <span className="text-[0.7rem] italic">Assistente está digitando…</span>
      {busy && (
        <Icon name="activity" className="ml-auto shrink-0 text-ryo-faint" />
      )}
    </div>
  );
}
