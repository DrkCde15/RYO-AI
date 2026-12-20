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
import { CommandPalette, type CommandItem } from "./components/CommandPalette";
import { Composer } from "./components/Composer";
import { MarketplaceView } from "./components/MarketplaceView";
import { MessageList } from "./components/MessageList";
import { ApprovalModal } from "./components/ApprovalModal";
import { ObservabilityView } from "./components/ObservabilityView";
import { SchedulerView } from "./components/SchedulerView";
import { SettingsDialog } from "./components/SettingsDialog";
import { Sidebar } from "./components/Sidebar";
import { TopBar } from "./components/TopBar";
import { WorkflowBuilderView } from "./components/WorkflowBuilderView";
import { fetchBackendInfo, getTauriInvoke } from "./desktop/bridge";
import { WORKSPACES } from "./navigation";
import type {
  AuthPhase,
  Message,
  MessageRole,
  Mode,
  Status,
  Theme,
  Workspace,
} from "./types";

const TOKEN_STORAGE_KEY = "ryo.desktop.token";
const THEME_STORAGE_KEY = "ryo.desktop.theme";

function browserBaseUrl(): string {
  return String(import.meta.env.VITE_API_BASE_URL ?? "");
}

function initialTheme(): Theme {
  try {
    return window.localStorage.getItem(THEME_STORAGE_KEY) === "light"
      ? "light"
      : "dark";
  } catch {
    return "dark";
  }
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
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [approval, setApproval] = useState<{
    tool: string;
    args: Record<string, unknown>;
    approvalId: string;
    timeoutSeconds?: number | null;
  } | null>(null);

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
    document.documentElement.dataset.theme = theme;
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // Preferência não persistida; o tema continua ativo na sessão.
    }
  }, [theme]);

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

  function toggleTheme() {
    setTheme((current) => (current === "dark" ? "light" : "dark"));
  }

  function startNewConversation() {
    if (busyRef.current) return;
    conversationIdRef.current = null;
    controllerRef.current = null;
    setMessages([]);
    setInput("");
    if (username) {
      setStatus({ text: `conectado · ${username}`, kind: "ok" });
    }
    window.setTimeout(() => textareaRef.current?.focus(), 0);
  }

  function handleSlashCommand(commandId: string): boolean {
    switch (commandId) {
      case "chat":
        setMode("chat");
        setWorkspace("chat");
        return true;
      case "agent":
        setMode("agent");
        setWorkspace("chat");
        return true;
      case "new":
        startNewConversation();
        return true;
      case "workflows":
        setWorkspace("workflows");
        return true;
      case "marketplace":
        setWorkspace("marketplace");
        return true;
      case "scheduler":
        setWorkspace("scheduler");
        return true;
      case "observability":
        setWorkspace("observability");
        return true;
      case "settings":
        setSettingsOpen(true);
        return true;
      case "theme":
        toggleTheme();
        return true;
      default:
        return false;
    }
  }

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented) return;
      const mod = event.metaKey || event.ctrlKey;
      const key = event.key.toLowerCase();

      if (
        mod &&
        !event.altKey &&
        (key === "k" || (event.shiftKey && key === "p"))
      ) {
        event.preventDefault();
        setSettingsOpen(false);
        setPaletteOpen((open) => !open);
        return;
      }
      if (mod && !event.altKey && !event.shiftKey && key === "b") {
        event.preventDefault();
        setSidebarCollapsed((collapsed) => !collapsed);
        return;
      }
      if (mod && !event.altKey && !event.shiftKey && key === ",") {
        event.preventDefault();
        setPaletteOpen(false);
        setSettingsOpen((open) => !open);
        return;
      }
      if (mod && !event.altKey && event.shiftKey && key === "n") {
        event.preventDefault();
        startNewConversation();
        return;
      }
      if (mod && !event.altKey && !event.shiftKey && key === "l") {
        event.preventDefault();
        setWorkspace("chat");
        window.setTimeout(() => textareaRef.current?.focus(), 0);
        return;
      }
      if (
        mod &&
        !event.altKey &&
        !event.shiftKey &&
        ["1", "2", "3", "4", "5"].includes(key)
      ) {
        event.preventDefault();
        const target = WORKSPACES[Number(key) - 1];
        if (target) setWorkspace(target.id);
      }
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [username]);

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

  function handleConfirmApproval() {
    const resolve =
      (window as unknown as { __ryoApprovalResolve?: (v: boolean) => void })
        .__ryoApprovalResolve;
    if (resolve) {
      resolve(true);
      (window as unknown as { __ryoApprovalResolve?: (v: boolean) => void }).__ryoApprovalResolve = undefined;
    }
    setApproval(null);
  }

  function handleCancelApproval() {
    const resolve =
      (window as unknown as { __ryoApprovalResolve?: (v: boolean) => void })
        .__ryoApprovalResolve;
    if (resolve) {
      resolve(false);
      (window as unknown as { __ryoApprovalResolve?: (v: boolean) => void }).__ryoApprovalResolve = undefined;
    }
    setApproval(null);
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

        const approved = await new Promise<boolean>((resolve) => {
          setApproval({
            tool: data.tool,
            args: data.args as Record<string, unknown>,
            approvalId: data.approval_id,
            timeoutSeconds: data.timeout_seconds ?? null,
          });
          // O modal resolve a promise via callbacks abaixo
          (window as unknown as { __ryoApprovalResolve?: (v: boolean) => void }).__ryoApprovalResolve = resolve;
        });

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

  const commands: CommandItem[] = [
    ...WORKSPACES.map((item) => ({
      id: `nav.${item.id}`,
      label: `Ir para ${item.label}`,
      hint: item.description,
      section: "Navegar",
      keywords: [item.id, item.label],
      icon: item.icon,
      shortcut: `Ctrl/⌘ ${item.shortcut}`,
      run: () => setWorkspace(item.id),
    })),
    {
      id: "session.new",
      label: "Nova conversa",
      hint: "Limpa a conversa atual e começa do zero",
      section: "Sessão",
      keywords: ["nova", "sessão", "limpar", "reset", "new"],
      icon: "plus",
      shortcut: "Ctrl/⌘ Shift N",
      run: startNewConversation,
    },
    {
      id: "session.chat",
      label: "Modo Chat",
      hint: "Conversa direta com streaming",
      section: "Sessão",
      keywords: ["chat", "conversa", "modo"],
      icon: "message",
      run: () => {
        setWorkspace("chat");
        setMode("chat");
      },
    },
    {
      id: "session.agent",
      label: "Modo Agente",
      hint: "Delegação com ferramentas e aprovação nativa",
      section: "Sessão",
      keywords: ["agente", "agent", "ferramentas", "modo"],
      icon: "workflow",
      run: () => {
        setWorkspace("chat");
        setMode("agent");
      },
    },
    {
      id: "appearance.theme",
      label: theme === "dark" ? "Ativar tema claro" : "Ativar tema escuro",
      hint: "Alterna a aparência da interface",
      section: "Aparência",
      keywords: ["tema", "theme", "claro", "escuro", "aparência"],
      icon: theme === "dark" ? "sun" : "moon",
      run: toggleTheme,
    },
    {
      id: "appearance.sidebar",
      label: sidebarCollapsed
        ? "Expandir barra lateral"
        : "Recolher barra lateral",
      hint: "Mais espaço para o conteúdo",
      section: "Aparência",
      keywords: ["barra", "lateral", "sidebar", "menu"],
      icon: "panel-left",
      shortcut: "Ctrl/⌘ B",
      run: () => setSidebarCollapsed((collapsed) => !collapsed),
    },
    {
      id: "system.settings",
      label: "Preferências e atalhos",
      hint: "Aparência e lista de atalhos",
      section: "Sistema",
      keywords: ["config", "settings", "atalhos", "preferências"],
      icon: "settings",
      shortcut: "Ctrl/⌘ ,",
      run: () => setSettingsOpen(true),
    },
    {
      id: "system.focus",
      label: "Focar campo de mensagem",
      hint: "Volta para a conversa e posiciona o cursor",
      section: "Sistema",
      keywords: ["composer", "input", "digitar", "foco"],
      icon: "message",
      shortcut: "Ctrl/⌘ L",
      run: () => {
        setWorkspace("chat");
        window.setTimeout(() => textareaRef.current?.focus(), 0);
      },
    },
  ];

  if (authPhase === "unauthenticated") {
    return (
      <AuthScreen
        onLogin={handleBrowserLogin}
        onRegister={handleBrowserRegister}
      />
    );
  }

  return (
    <div className="flex h-screen overflow-hidden bg-ryo-bg text-ryo-text">
      <Sidebar
        workspace={workspace}
        onWorkspaceChange={setWorkspace}
        collapsed={sidebarCollapsed}
        theme={theme}
        busy={busy}
        onNewConversation={startNewConversation}
        onToggleTheme={toggleTheme}
        onOpenSettings={() => setSettingsOpen(true)}
        onOpenPalette={() => setPaletteOpen(true)}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar
          status={status}
          workspace={workspace}
          mode={mode}
          onModeChange={setMode}
          onOpenPalette={() => setPaletteOpen(true)}
          sidebarCollapsed={sidebarCollapsed}
          onToggleSidebar={() => setSidebarCollapsed((collapsed) => !collapsed)}
        />
        {workspace === "chat" ? (
          <>
            <MessageList
              messages={messages}
              username={username}
              containerRef={messagesContainerRef}
              busy={busy}
            />
            <Composer
              value={input}
              onChange={setInput}
              onSend={() => {
                void send();
              }}
              onCommand={handleSlashCommand}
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
      <CommandPalette
        open={paletteOpen}
        commands={commands}
        onClose={() => setPaletteOpen(false)}
      />
      <SettingsDialog
        open={settingsOpen}
        theme={theme}
        onThemeChange={setTheme}
        onClose={() => setSettingsOpen(false)}
      />
      {approval && (
        <ApprovalModal
          open={true}
          tool={approval.tool}
          args={approval.args}
          timeoutSeconds={approval.timeoutSeconds}
          onConfirm={handleConfirmApproval}
          onCancel={handleCancelApproval}
        />
      )}
    </div>
  );
}
