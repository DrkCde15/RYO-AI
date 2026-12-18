import type { KeyboardEvent, RefObject } from "react";
import type { Mode } from "../types";

interface ComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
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
  busy,
  mode,
  textareaRef,
}: ComposerProps) {
  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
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
    <footer className="flex gap-2.5 border-t border-ryo-border bg-ryo-elevated px-5 pt-3.5 pb-4">
      <textarea
        ref={textareaRef}
        aria-label="Mensagem"
        rows={2}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={handleKeyDown}
        placeholder={PLACEHOLDERS[mode]}
        className="flex-1 resize-none rounded-xl border border-ryo-border bg-ryo-bg px-3.5 py-2.5 text-[0.92rem] text-ryo-text outline-none focus:border-ryo-accent"
      />
      <button
        type="button"
        onClick={onSend}
        className="cursor-pointer rounded-xl border-0 bg-ryo-accent px-5 font-bold text-[#0b1020] hover:brightness-110"
      >
        {busy ? "Parar" : "Enviar"}
      </button>
    </footer>
  );
}
