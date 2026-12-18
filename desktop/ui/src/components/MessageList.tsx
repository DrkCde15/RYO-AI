import type { RefObject } from "react";
import type { Message } from "../types";

interface MessageListProps {
  messages: Message[];
  username: string;
  containerRef: RefObject<HTMLElement | null>;
}

const ROLE_STYLES: Record<Message["role"], string> = {
  user: "self-end border border-[#2f427a] bg-[#1d2b52]",
  assistant: "self-start border border-ryo-border bg-ryo-elevated",
  system: "self-center px-2.5 py-1 text-xs text-ryo-muted",
  error: "self-start border border-red-800 bg-[#2a1215] text-red-200",
};

export function MessageList({
  messages,
  username,
  containerRef,
}: MessageListProps) {
  return (
    <main
      id="messages"
      ref={containerRef}
      aria-live="polite"
      className="flex flex-1 flex-col gap-3.5 overflow-y-auto p-6"
    >
      {messages.length === 0 && (
        <section id="empty-state" className="m-auto max-w-[420px] text-center text-ryo-muted">
          <h2 className="mb-1.5 text-xl font-semibold text-ryo-text">
            Como posso ajudar?
          </h2>
          <p>
            Pergunte algo no modo <strong>Chat</strong> ou peça uma tarefa no
            modo <strong>Agente</strong>.
          </p>
        </section>
      )}

      {messages.map((msg) => (
        <div
          key={msg.id}
          data-role={msg.role}
          className={`max-w-[82%] whitespace-pre-wrap break-words rounded-xl px-4 py-3 text-[0.92rem] leading-relaxed ${ROLE_STYLES[msg.role]}`}
        >
          {(msg.role === "assistant" || msg.role === "user") && (
            <div className="mb-1 text-[0.7rem] uppercase tracking-wider text-ryo-muted">
              {msg.role === "assistant" ? "RYO" : username || "Você"}
            </div>
          )}
          <div>{msg.content}</div>
        </div>
      ))}
    </main>
  );
}
