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
import {
  attachmentKind,
  validateAttachmentFile,
} from "./attachments";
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
import {
  confirmTool,
  fetchBackendInfo,
  getTauriInvoke,
  selectedFileToFile,
  type SelectedAttachmentFile,
} from "./desktop/bridge";
import { WORKSPACES } from "./navigation";
import type {
  AuthPhase,
  Message,
  MessageAttachment,
  MessageRole,
  Mode,
  PendingAttachment,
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
  const [attachments, setAttachments] = useState<PendingAttachment[]>([]);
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
  const attachmentSeqRef = useRef(0);
  const attachmentsRef = useRef<PendingAttachment[]>([]);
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

  function revokePreview(item: PendingAttachment) {
    if (item.previewUrl && typeof URL.revokeObjectURL === "function") {
      try {
        URL.revokeObjectURL(item.previewUrl);
      } catch {
        // URL de prévia já indisponível.
      }
    }
  }

  function createPreviewUrl(file: File): string | undefined {
    if (typeof URL.createObjectURL !== "function") return undefined;
    try {
      return URL.createObjectURL(file);
    } catch {
      // Ambiente sem suporte a object URL: o upload continua sem prévia.
      return undefined;
    }
  }

  function updateAttachment(
    localId: string,
    updater: (item: PendingAttachment) => PendingAttachment,
  ) {
    setAttachments((prev) =>
      prev.map((item) => (item.localId === localId ? updater(item) : item)),
    );
  }

  async function uploadPendingAttachment(localId: string, file: File) {
    try {
      const client = clientRef.current;
      if (!client) throw new Error("não conectado ao backend");
      updateAttachment(localId, (item) => ({ ...item, progress: 50 }));
      const uploaded = await client.uploadAttachment(file);
      updateAttachment(localId, (item) => ({
        ...item,
        status: "ready",
        progress: 100,
        attachmentId: uploaded.id,
        mimeType: uploaded.mime_type,
        kind: uploaded.kind,
        name: uploaded.filename,
        size: uploaded.file_size,
      }));
    } catch (err) {
      updateAttachment(localId, (item) => ({
        ...item,
        status: "error",
        error: errorMessage(err),
      }));
    }
  }

  function isDuplicateAttachment(
    name: string,
    size: number,
    existing: PendingAttachment[],
  ): boolean {
    return existing.some(
      (item) =>
        item.name === name &&
        item.size === size &&
        (item.status === "uploading" || item.status === "ready"),
    );
  }

  function addFiles(files: File[]) {
    let existingCount = attachments.length;
    const seenInBatch = new Set<string>();
    const newItems: PendingAttachment[] = [];
    const pendingUploads: Array<{ localId: string; file: File }> = [];

    for (const file of files) {
      const batchKey = `${file.name}:${file.size}`;
      if (
        seenInBatch.has(batchKey) ||
        isDuplicateAttachment(file.name, file.size, attachments)
      ) {
        continue;
      }
      seenInBatch.add(batchKey);

      const localId = `attachment-${attachmentSeqRef.current++}`;
      const kind = attachmentKind(file.name);
      const error = validateAttachmentFile(file, existingCount);
      existingCount += 1;
      if (error || !kind) {
        newItems.push({
          localId,
          name: file.name || "arquivo",
          size: file.size,
          kind: kind ?? "document",
          mimeType: file.type || "",
          status: "error",
          error: error ?? "Formato não suportado.",
        });
        continue;
      }
      const previewUrl =
        kind === "image" ? createPreviewUrl(file) : undefined;
      newItems.push({
        localId,
        name: file.name,
        size: file.size,
        kind,
        mimeType: file.type || "",
        status: "uploading",
        progress: 25,
        previewUrl,
      });
      pendingUploads.push({ localId, file });
    }

    if (newItems.length === 0) return;
    setAttachments((prev) => [...prev, ...newItems]);
    for (const pending of pendingUploads) {
      void uploadPendingAttachment(pending.localId, pending.file);
    }
  }

  function addNativeFiles(items: SelectedAttachmentFile[]) {
    const validFiles: File[] = [];
    const errorItems: PendingAttachment[] = [];

    for (const item of items) {
      if (item.error) {
        const localId = `attachment-${attachmentSeqRef.current++}`;
        errorItems.push({
          localId,
          name: item.name || "arquivo",
          size: item.size || 0,
          kind: attachmentKind(item.name) ?? "document",
          mimeType: item.mime_type || "",
          status: "error",
          error: item.error,
        });
        continue;
      }
      validFiles.push(selectedFileToFile(item));
    }

    if (errorItems.length > 0) {
      setAttachments((prev) => [...prev, ...errorItems]);
    }
    if (validFiles.length > 0) {
      addFiles(validFiles);
    }
  }

  function removeAttachment(localId: string) {
    const target = attachments.find((item) => item.localId === localId);
    if (target) revokePreview(target);
    setAttachments((prev) => prev.filter((item) => item.localId !== localId));
  }

  function clearAttachments() {
    for (const item of attachments) revokePreview(item);
    setAttachments([]);
  }

  useEffect(() => {
    attachmentsRef.current = attachments;
  }, [attachments]);

  useEffect(
    () => () => {
      for (const item of attachmentsRef.current) {
        if (item.previewUrl && typeof URL.revokeObjectURL === "function") {
          try {
            URL.revokeObjectURL(item.previewUrl);
          } catch {
            // URL de prévia já indisponível.
          }
        }
      }
    },
    [],
  );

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
    clearAttachments();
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
    attachmentIds: string[] = [],
  ) {
    const payload: ChatRequestPayload = {
      messages: history,
      ...(conversationIdRef.current
        ? { conversation_id: conversationIdRef.current }
        : {}),
      ...(attachmentIds.length > 0 ? { attachment_ids: attachmentIds } : {}),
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
    attachmentIds: string[] = [],
  ) {
    const payload: AgentRequest = {
      objective,
      ...(conversationIdRef.current
        ? { session_id: conversationIdRef.current }
        : {}),
      ...(attachmentIds.length > 0 ? { attachment_ids: attachmentIds } : {}),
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

        const invoke = getTauriInvoke();
        let approved: boolean;
        if (invoke) {
          // No desktop nativo usa o diálogo do sistema, que fica sempre
          // visível sobre a janela e não depende de contagem na UI.
          approved = await confirmTool(
            data.tool,
            data.args as Record<string, unknown>,
            invoke,
          );
        } else {
          approved = await new Promise<boolean>((resolve) => {
            setApproval({
              tool: data.tool,
              args: data.args as Record<string, unknown>,
              approvalId: data.approval_id,
              timeoutSeconds: data.timeout_seconds ?? null,
            });
            // O modal resolve a promise via callbacks abaixo
            (window as unknown as { __ryoApprovalResolve?: (v: boolean) => void }).__ryoApprovalResolve = resolve;
          });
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
          const expired =
            typeof err === "object" &&
            err !== null &&
            "status" in err &&
            (err as { status?: number }).status === 404;
          appendMessage(
            createMessage(
              "error",
              expired
                ? "A aprovação expirou antes da confirmação. Envie a mensagem novamente."
                : `Falha ao responder aprovação: ${errorMessage(err)}`,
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
    const uploading = attachments.some((item) => item.status === "uploading");
    const hasErrors = attachments.some((item) => item.status === "error");
    const ready = attachments.filter(
      (item) => item.status === "ready" && item.attachmentId,
    );
    if (uploading || hasErrors) return;
    if (!text && ready.length === 0) return;

    const attachmentIds = ready.map((item) => item.attachmentId as string);
    const attachmentChips: MessageAttachment[] = ready.map((item) => ({
      name: item.name,
      kind: item.kind,
    }));

    setInput("");
    clearAttachments();
    const userMessage: Message = {
      ...createMessage("user", text),
      ...(attachmentChips.length > 0 ? { attachments: attachmentChips } : {}),
    };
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
        const objective = text || "Analise os anexos enviados.";
        await runAgent(
          client,
          objective,
          assistant.id,
          controller.signal,
          attachmentIds,
        );
      } else {
        await runChat(
          client,
          history,
          assistant.id,
          controller.signal,
          attachmentIds,
        );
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
              attachments={attachments}
              onAddFiles={addFiles}
              onAddNativeFiles={addNativeFiles}
              onRemoveAttachment={removeAttachment}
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
        onLoadAISettings={() => {
          const client = clientRef.current;
          if (!client) throw new Error("não conectado ao backend");
          return client.getAISettings();
        }}
        onSaveAISettings={(payload) => {
          const client = clientRef.current;
          if (!client) throw new Error("não conectado ao backend");
          return client.saveAISettings(payload);
        }}
        onDeleteAISettings={async () => {
          const client = clientRef.current;
          if (!client) throw new Error("não conectado ao backend");
          await client.deleteAISettings();
        }}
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
