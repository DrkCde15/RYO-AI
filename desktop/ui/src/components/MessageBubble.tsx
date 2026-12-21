import type { Message } from "../types";
import { Icon } from "./icons";
import { TypingIndicator } from "./TypingIndicator";

interface MessageBubbleProps {
  msg: Message;
  username: string;
  busy: boolean;
}

const ROLE_STYLES: Record<Message["role"], string> = {
  user: "self-end border border-ryo-border-strong bg-ryo-user",
  assistant: "self-start border border-ryo-border bg-ryo-elevated",
  system: "self-center px-2.5 py-1 text-xs text-ryo-muted",
  error: "self-start border border-red-800 bg-[#2a1215] text-red-200",
};

const AVATAR_STYLES: Record<Message["role"], string> = {
  user: "w-8 h-8 rounded-full bg-ryo-user flex items-center justify-center text-ryo-on-accent",
  assistant:
    "w-8 h-8 rounded-full bg-gradient-to-br from-ryo-accent to-violet-400 flex items-center justify-center text-ryo-on-accent font-extrabold",
  system: "hidden",
  error: "w-8 h-8 rounded-full bg-red-800 flex items-center justify-center text-red-200",
};

export function MessageBubble({ msg, username, busy }: MessageBubbleProps) {
  const isUser = msg.role === "user";
  const isAssistant = msg.role === "assistant";
  const avatarLabel =
    msg.role === "assistant" || msg.role === "error"
      ? "R"
      : username.charAt(0).toUpperCase();

  return (
    <div
      data-role={msg.role}
      className={`flex ${isUser ? "self-end" : "self-start"} gap-2 animate-slide-in`}
    >
      {!isUser && (
        <div
          className={AVATAR_STYLES[msg.role]}
          aria-hidden="true"
        >
          {avatarLabel}
        </div>
      )}

      <div className="max-w-[82%] rounded-xl px-4 py-3 text-[0.92rem] leading-relaxed">
        {(msg.role === "assistant" || msg.role === "user") && (
          <div className="mb-1 text-[0.7rem] uppercase tracking-wider text-ryo-muted">
            {msg.role === "assistant" ? "RYO" : username || "Você"}
          </div>
        )}
        <div className={ROLE_STYLES[msg.role]}>
          {msg.attachments && msg.attachments.length > 0 && (
            <div className="mb-1.5 flex flex-wrap gap-1.5">
              {msg.attachments.map((attachment, index) => (
                <span
                  key={`${attachment.name}-${index}`}
                  className="inline-flex items-center gap-1 rounded-md border border-ryo-border bg-ryo-elevated px-1.5 py-0.5 text-[0.68rem] text-ryo-muted"
                >
                  <Icon
                    name={attachment.kind === "image" ? "image" : "file"}
                    size={12}
                  />
                  {attachment.name}
                </span>
              ))}
            </div>
          )}
          {msg.content}
          {isAssistant && busy && (
            <div className="mt-2 pt-2 border-t border-ryo-border">
              <TypingIndicator busy={true} />
            </div>
          )}
        </div>
        <time className="block mt-1 text-xs text-ryo-faint">
          {new Date().toLocaleTimeString("pt-BR", {
            hour: "2-digit",
            minute: "2-digit",
          })}
        </time>
      </div>

      {isUser && (
        <div className={AVATAR_STYLES[msg.role]} aria-hidden="true">
          {avatarLabel}
        </div>
      )}
    </div>
  );
}
