import { useEffect, useRef, useState } from "react";
import { ApiClient, errorMessage } from "./api/client";
import type {
  AgentEventMap,
  AgentRequest,
  ChatEventMap,
  ChatMessageIn,
  ChatRequestPayload,
  EventHandlers,
} from "./api/types";
import { AuthScreen } from "./components/AuthScreen";
import { Composer } from "./components/Composer";
import { MarketplaceView } from "./components/MarketplaceView";
import { MessageList } from "./components/MessageList";
import { ObservabilityView } from "./components/ObservabilityView";
import { SchedulerView } from "./components/SchedulerView";
import { TopBar } from "./components/TopBar";
import { WorkflowBuilderView } from "./components/WorkflowBuilderView";
import { confirmTool, fetchBackendInfo, getTauriInvoke } from "./desktop/bridge";
import type {
  AuthPhase,
  Message,
  MessageRole,
  Mode,
  Status,
  Workspace,
} from "./types";

const TOKEN_STORAGE_KEY = "ryo.desktop.token";

function browserBaseUrl(): string {
  return String(import.meta.env.VITE_API_BASE_URL ?? "");
}

function isAbortError(err: unknown): boolean {
  if (!err || typeof err !== "object" || !("name" in err)) return false;
  return (err as { name?: unknown }).name === "AbortError";
}

export function App() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [mode, setModeState] = useState<Mode>("chat");
  const [workspace, setWorkspace] = useState<Workspace>("chat");
  const [busy, setBusy] = useState(false);
  const [input, setInput] = useState("");
  const [status, setStatus] = useState<Status>({
    text: "conectando ao backend…",
    kind: "connecting",
  });
  const [username, setUsername] = useState("");
  const [authPhase, setAuthPhase] = useState<AuthPhase>("booting");

  const clientRef = useRef<ApiClient | null>(null);
  const invokeRef = useRef<
    ((command: string, args?: Record<string, unknown>) => Promise<unknown>) | null
  >(null);
  const conversationIdRef = useRef<string | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const busyRef = useRef(false);
  const nextMessageIdRef = useRef(0);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const messagesContainerRef = useRef<HTMLElement>(null);

  function createMessage(role: MessageRole, content = ""): Message {
    return { id: nextMessageIdRef.current++, role, content };
  }

  function updateMessage(id: number, updater: (message: Message) => Message) {
    setMessages((prev) =>
      prev.map((message) => (message.id === id ? updater(message) : message)),
    );
  }

  function appendMessage(message: Message) {
    setMessages((prev) => [...prev, message]);
  }

  function updateBusy(value: boolean) {
    busyRef.current = value;
    setBusy(value);
  }

  useEffect(() => {
    let cancelled = false;

    async function boot() {
      const invoke = getTauriInvoke();
      invokeRef.current = invoke;

      if (invoke) {
        try {
          const info = await fetchBackendInfo(invoke);
          const client = new ApiClient({
            baseUrl: info.base_url,
            token: info.token,
          });
          const me = await client.me();
          if (cancelled) return;
          clientRef.current = client;
          setUsername(me.username);
          setStatus({ text: `conectado · ${me.username}`, kind: "ok" });
          setAuthPhase("ready");
        } catch (err) {
          if (cancelled) return;
          setStatus({ text: `offline: ${errorMessage(err)}`, kind: "error" });
          setAuthPhase("offline");
        }
        return;
      }

      // Fora do Tauri (navegador/dev): usa token salvo ou tela de login.
      const baseUrl = browserBaseUrl();
      const stored = window.localStorage.getItem(TOKEN_STORAGE_KEY);
      if (stored) {
        const client = new ApiClient({ baseUrl, token: stored });
        try {
          const me = await client.me();
          if (cancelled) return;
          clientRef.current = client;
          setUsername(me.username);
          setStatus({ text: `conectado · ${me.username}`, kind: "ok" });
          setAuthPhase("ready");
          return;
        } catch {
          window.localStorage.removeItem(TOKEN_STORAGE_KEY);
        }
      }

      if (!cancelled) {
        setStatus({ text: "faça login para continuar", kind: "connecting" });
        setAuthPhase("unauthenticated");
      }
    }

    void boot();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (authPhase === "ready") textareaRef.current?.focus();
  }, [authPhase]);

  useEffect(() => {
    const el = messagesContainerRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages]);

  async function handleBrowserLogin(user: string, password: string) {
    const baseUrl = browserBaseUrl();
    const anonymous = new ApiClient({ baseUrl, token: "" });
    const session = await anonymous.login(user, password);
    const client = new ApiClient({ baseUrl, token: session.token });
    const me = await client.me();
    window.localStorage.setItem(TOKEN_STORAGE_KEY, session.token);
    clientRef.current = client;
    setUsername(me.username);
    setStatus({ text: `conectado · ${me.username}`, kind: "ok" });
    setAuthPhase("ready");
  }

  async function handleBrowserRegister(user: string, password: string) {
    const baseUrl = browserBaseUrl();
    const anonymous = new ApiClient({ baseUrl, token: "" });
    await anonymous.register({ username: user, password });
    await handleBrowserLogin(user, password);
  }

  function setMode(next: Mode) {
    // Troca de modo é bloqueada durante um stream em andamento (como na UI
    // original); o usuário precisa parar antes de alternar Chat/Agente.
    if (busyRef.current) return;
    setModeState(next);
  }

  async function runChat(
    client: ApiClient,
    history: ChatMessageIn[],
    assistantId: number,
    signal: AbortSignal,
  ) {
    const payload: ChatRequestPayload = {
      messages: history,
      ...(conversationIdRef.current
        ? { conversation_id: conversationIdRef.current }
        : {}),
    };

    const handlers: EventHandlers<ChatEventMap> = {
      start: (data) => {
        if (data.conversation_id) {
          conversationIdRef.current = data.conversation_id;
        }
        setStatus({ text: `${data.provider} · ${data.model}`, kind: "ok" });
      },
      token: (data) => {
        updateMessage(assistantId, (message) => ({
          ...message,
          content: message.content + data.text,
        }));
      },
      done: (data) => {
        if (data.conversation_id) {
          conversationIdRef.current = data.conversation_id;
        }
        if (data.content) {
          updateMessage(assistantId, (message) => ({
            ...message,
            content: data.content,
          }));
        }
      },
      error: (data) => {
        updateMessage(assistantId, (message) => ({
          ...message,
          role: "error",
          content: `Erro: ${data.detail}`,
        }));
      },
    };

    await client.chatStream(payload, handlers, signal);
  }

  async function runAgent(
    client: ApiClient,
    objective: string,
    assistantId: number,
    signal: AbortSignal,
  ) {
    const payload: AgentRequest = {
      objective,
      ...(conversationIdRef.current
        ? { session_id: conversationIdRef.current }
        : {}),
    };

    const handlers: EventHandlers<AgentEventMap> = {
      start: () => {
        updateMessage(assistantId, (message) => ({
          ...message,
          content: "Planejando…",
        }));
      },
      approval_request: async (data) => {
        updateMessage(assistantId, (message) => ({
          ...message,
          content: `Aguardando aprovação para "${data.tool}"…`,
        }));

        let approved = false;
        try {
          approved = await confirmTool(data.tool, data.args, invokeRef.current);
        } catch (err) {
          console.error(err);
        }

        appendMessage(
          createMessage(
            "system",
            `${approved ? "Aprovado" : "Negado"}: ${data.tool}`,
          ),
        );

        try {
          await client.resolveApproval(data.approval_id, approved);
        } catch (err) {
          appendMessage(
            createMessage(
              "error",
              `Falha ao responder aprovação: ${errorMessage(err)}`,
            ),
          );
        }
      },
      done: (data) => {
        updateMessage(assistantId, (message) => ({
          ...message,
          content: data.content || "(sem resultado)",
        }));
      },
      error: (data) => {
        updateMessage(assistantId, (message) => ({
          ...message,
          role: "error",
          content: `Erro: ${data.detail}`,
        }));
      },
    };

    await client.agentStream(payload, handlers, signal);
  }

  async function send() {
    if (busyRef.current) {
      controllerRef.current?.abort();
      return;
    }

    const text = input.trim();
    if (!text) return;

    setInput("");
    const userMessage = createMessage("user", text);
    const history: ChatMessageIn[] = [...messages, userMessage]
      .filter((m) => m.role === "user" || m.role === "assistant")
      .map((m) => ({
        role: m.role as "user" | "assistant",
        content: m.content,
      }));

    setMessages((prev) => [...prev, userMessage]);
    const controller = new AbortController();
    controllerRef.current = controller;
    updateBusy(true);

    const assistant = createMessage("assistant", "");
    setMessages((prev) => [...prev, assistant]);

    try {
      const client = clientRef.current;
      if (!client) throw new Error("não conectado ao backend");
      if (mode === "agent") {
        await runAgent(client, text, assistant.id, controller.signal);
      } else {
        await runChat(client, history, assistant.id, controller.signal);
      }
    } catch (err) {
      if (isAbortError(err)) {
        updateMessage(assistant.id, (message) =>
          message.role === "assistant"
            ? { ...message, content: `${message.content}\n\n(cancelado)`.trim() }
            : message,
        );
      } else {
        appendMessage(createMessage("error", `Erro: ${errorMessage(err)}`));
        setStatus({
          text: "erro de conexão com o backend",
          kind: "error",
        });
      }
    } finally {
      updateBusy(false);
      if (controllerRef.current === controller) controllerRef.current = null;
    }
  }

  if (authPhase === "unauthenticated") {
    return (
      <AuthScreen
        onLogin={handleBrowserLogin}
        onRegister={handleBrowserRegister}
      />
    );
  }

  return (
    <div className="flex h-screen flex-col bg-ryo-bg text-ryo-text">
      <TopBar
        status={status}
        workspace={workspace}
        onWorkspaceChange={setWorkspace}
        mode={mode}
        onModeChange={setMode}
      />
      {workspace === "chat" ? (
        <>
          <MessageList
            messages={messages}
            username={username}
            containerRef={messagesContainerRef}
          />
          <Composer
            value={input}
            onChange={setInput}
            onSend={() => {
              void send();
            }}
            busy={busy}
            mode={mode}
            textareaRef={textareaRef}
          />
        </>
      ) : workspace === "workflows" ? (
        <WorkflowBuilderView client={clientRef.current} />
      ) : workspace === "marketplace" ? (
        <MarketplaceView client={clientRef.current} />
      ) : workspace === "scheduler" ? (
        <SchedulerView client={clientRef.current} />
      ) : (
        <ObservabilityView client={clientRef.current} />
      )}
    </div>
  );
}
