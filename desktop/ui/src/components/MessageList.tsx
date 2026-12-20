import type { RefObject } from "react";
import type { Message } from "../types";
import { MessageBubble } from "./MessageBubble";

interface MessageListProps {
  messages: Message[];
  username: string;
  containerRef: RefObject<HTMLElement | null>;
  busy: boolean;
}

export function MessageList({
  messages,
  username,
  containerRef,
  busy,
}: MessageListProps) {
  return (
    <main
      id="messages"
      ref={containerRef}
      aria-live="polite"
      className="flex flex-1 flex-col gap-3.5 overflow-y-auto p-6"
    >
      {messages.length === 0 && (
        <section
          id="empty-state"
          className="m-auto max-w-[460px] text-center text-ryo-muted"
        >
          <span
            aria-hidden="true"
            className="mx-auto mb-4 grid h-11 w-11 place-items-center rounded-2xl border border-ryo-border bg-ryo-elevated text-lg font-extrabold text-ryo-accent"
          >
            R
          </span>
          <h2 className="mb-1.5 text-xl font-semibold text-ryo-text">
            Como posso ajudar?
          </h2>
          <p className="m-0 text-sm leading-relaxed">
            Pergunte algo no modo <strong className="text-ryo-text">Chat</strong>{" "}
            ou peça uma tarefa no modo{" "}
            <strong className="text-ryo-text">Agente</strong>. Use{" "}
            <kbd className="rounded border border-ryo-border bg-ryo-elevated px-1.5 py-0.5 font-mono text-xs text-ryo-text">
              /
            </kbd>{" "}
            para comandos rápidos e{" "}
            <kbd className="rounded border border-ryo-border bg-ryo-elevated px-1.5 py-0.5 font-mono text-xs text-ryo-text">
              ⌘K
            </kbd>{" "}
            para a paleta.
          </p>
        </section>
      )}

      {messages.map((msg) => (
        <MessageBubble
          key={msg.id}
          msg={msg}
          username={username}
          busy={busy && msg.role === "assistant"}
        />
      ))}
    </main>
  );
}
