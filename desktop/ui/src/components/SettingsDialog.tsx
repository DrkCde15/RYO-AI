import { useEffect, useState, type FormEvent } from "react";
import type {
  AISettingsResponse,
  AISettingsStatus,
  AISettingsUpdateRequest,
} from "../api/types";
import type { Theme } from "../types";
import { Icon } from "./icons";

interface SettingsDialogProps {
  open: boolean;
  theme: Theme;
  onThemeChange: (theme: Theme) => void;
  onLoadAISettings: () => Promise<AISettingsResponse>;
  onSaveAISettings: (
    payload: AISettingsUpdateRequest,
  ) => Promise<AISettingsStatus>;
  onDeleteAISettings: () => Promise<void>;
  onClose: () => void;
}

const SHORTCUTS: Array<{ keys: string; label: string }> = [
  { keys: "Ctrl/⌘ K", label: "Abrir paleta de comandos" },
  { keys: "Ctrl/⌘ B", label: "Alternar barra lateral" },
  { keys: "Ctrl/⌘ ,", label: "Preferências e atalhos" },
  { keys: "Ctrl/⌘ 1…5", label: "Trocar de área de trabalho" },
  { keys: "Ctrl/⌘ Shift N", label: "Iniciar nova conversa" },
  { keys: "Enter", label: "Enviar mensagem ou executar comando" },
  { keys: "Shift Enter", label: "Quebrar linha no composer" },
  { keys: "Esc", label: "Fechar diálogos e menus" },
];

interface Feedback {
  kind: "ok" | "error";
  text: string;
}

export function SettingsDialog({
  open,
  theme,
  onThemeChange,
  onLoadAISettings,
  onSaveAISettings,
  onDeleteAISettings,
  onClose,
}: SettingsDialogProps) {
  const [settings, setSettings] = useState<AISettingsResponse | null>(null);
  const [provider, setProvider] = useState("groq");
  const [apiKey, setApiKey] = useState("");
  const [modelName, setModelName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<Feedback | null>(null);

  useEffect(() => {
    if (!open) return;
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setFeedback(null);
    setApiKey("");
    setShowKey(false);
    onLoadAISettings()
      .then((data) => {
        if (cancelled) return;
        setSettings(data);
        const active = data.active;
        const initialProvider = active?.provider || "groq";
        const option = data.providers?.find((p) => p.name === initialProvider);
        setProvider(initialProvider);
        setModelName(active?.model_name || option?.default_model || "");
        setBaseUrl(active?.base_url || option?.base_url || "");
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setFeedback({
            kind: "error",
            text: err instanceof Error ? err.message : "Falha ao carregar configuração de IA",
          });
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, onLoadAISettings]);

  if (!open) return null;

  function handleProviderChange(next: string) {
    setProvider(next);
    const option = settings?.providers?.find((p) => p.name === next);
    if (option) {
      setModelName(option.default_model || "");
      setBaseUrl(option.base_url || "");
    }
    setFeedback(null);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setFeedback(null);
    if (!apiKey.trim()) {
      setFeedback({ kind: "error", text: "Informe uma chave de API." });
      return;
    }
    if (!modelName.trim()) {
      setFeedback({ kind: "error", text: "Informe o nome do modelo." });
      return;
    }
    if (provider === "custom" && !baseUrl.trim()) {
      setFeedback({ kind: "error", text: "Informe a URL base do provedor personalizado." });
      return;
    }
    setSaving(true);
    try {
      const status = await onSaveAISettings({
        provider,
        api_key: apiKey.trim(),
        model_name: modelName.trim(),
        ...(baseUrl.trim() ? { base_url: baseUrl.trim() } : {}),
      });
      setSettings((prev) => ({ providers: prev?.providers ?? [], active: status }));
      setApiKey("");
      setShowKey(false);
      setFeedback({
        kind: "ok",
        text: "Configuração salva e ativa para chat e agente.",
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Falha ao salvar configuração de IA",
      });
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete() {
    setFeedback(null);
    setSaving(true);
    try {
      await onDeleteAISettings();
      const data = await onLoadAISettings();
      setSettings(data);
      const active = data.active;
      const option = data.providers?.find((p) => p.name === active?.provider);
      setProvider(active?.provider || "groq");
      setModelName(active?.model_name || option?.default_model || "");
      setBaseUrl(active?.base_url || option?.base_url || "");
      setApiKey("");
      setFeedback({
        kind: "ok",
        text: "Credenciais removidas; usando a configuração do ambiente.",
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Falha ao remover credenciais",
      });
    } finally {
      setSaving(false);
    }
  }

  const active = settings?.active;
  const statusText = active?.has_api_key
    ? active.source === "user"
      ? `Chave própria ativa${active.api_key_masked ? ` (${active.api_key_masked})` : ""}`
      : "Usando chave configurada no ambiente"
    : "Nenhuma chave configurada";

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/55 px-4 py-10 backdrop-blur-[2px]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Preferências e atalhos"
        className="w-full max-w-2xl rounded-2xl border border-ryo-border-strong bg-ryo-elevated shadow-2xl"
      >
        <header className="flex items-start justify-between gap-4 border-b border-ryo-border px-5 py-4">
          <div>
            <h2 className="m-0 text-base font-semibold">Preferências e atalhos</h2>
            <p className="m-0 mt-1 text-xs text-ryo-muted">
              Provedor de IA, aparência e teclado do RYO Desktop.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Fechar preferências"
            className="cursor-pointer rounded-lg border border-ryo-border bg-ryo-bg p-1.5 text-ryo-muted hover:text-ryo-text"
          >
            <Icon name="x" />
          </button>
        </header>

        <div className="space-y-6 p-5">
          <section aria-labelledby="settings-ai-title">
            <h3
              id="settings-ai-title"
              className="m-0 text-xs font-semibold uppercase tracking-[0.14em] text-ryo-faint"
            >
              Provedor de IA
            </h3>
            <p className="mt-1 mb-3 text-sm text-ryo-muted">
              Configure sua chave de API, o provedor e o modelo usados no chat e
              no agente. A chave é armazenada criptografada no backend e nunca é
              devolvida ao app.
            </p>

            <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
              <span className="rounded-md border border-ryo-border bg-ryo-bg px-2 py-1 text-ryo-muted">
                {loading ? "Carregando…" : statusText}
              </span>
              {active?.model_name && (
                <span className="rounded-md border border-ryo-border bg-ryo-bg px-2 py-1 font-mono text-ryo-text">
                  {active.provider} / {active.model_name}
                </span>
              )}
            </div>

            <form onSubmit={(event) => void handleSubmit(event)} className="space-y-3">
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block text-xs text-ryo-muted">
                  Provedor
                  <select
                    aria-label="Provedor de IA"
                    value={provider}
                    onChange={(event) => handleProviderChange(event.target.value)}
                    className="mt-1 w-full rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                  >
                    {(settings?.providers ?? []).map((option) => (
                      <option key={option.name} value={option.name}>
                        {option.label}
                        {option.configured ? " ✓" : ""}
                      </option>
                    ))}
                    {!settings?.providers?.length && (
                      <option value="groq">Groq</option>
                    )}
                  </select>
                </label>

                <label className="block text-xs text-ryo-muted">
                  Modelo
                  <input
                    aria-label="Modelo de IA"
                    type="text"
                    value={modelName}
                    onChange={(event) => setModelName(event.target.value)}
                    placeholder="ex.: openai/gpt-oss-120b"
                    className="mt-1 w-full rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                  />
                </label>
              </div>

              <label className="block text-xs text-ryo-muted">
                Chave de API
                <div className="mt-1 flex gap-2">
                  <input
                    aria-label="Chave de API"
                    type={showKey ? "text" : "password"}
                    value={apiKey}
                    onChange={(event) => setApiKey(event.target.value)}
                    placeholder={
                      active?.source === "user"
                        ? "Digite uma nova chave para substituir"
                        : "Cole sua chave de API"
                    }
                    autoComplete="off"
                    className="w-full rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                  />
                  <button
                    type="button"
                    onClick={() => setShowKey((current) => !current)}
                    className="shrink-0 cursor-pointer rounded-lg border border-ryo-border bg-ryo-bg px-3 text-xs text-ryo-muted hover:text-ryo-text"
                  >
                    {showKey ? "Ocultar" : "Mostrar"}
                  </button>
                </div>
              </label>

              <label className="block text-xs text-ryo-muted">
                URL base {provider === "custom" ? "(obrigatória)" : "(opcional)"}
                <input
                  aria-label="URL base da API"
                  type="url"
                  value={baseUrl}
                  onChange={(event) => setBaseUrl(event.target.value)}
                  placeholder="https://api.groq.com/openai/v1"
                  className="mt-1 w-full rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
                />
              </label>

              <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                {active?.source === "user" && (
                  <button
                    type="button"
                    onClick={() => void handleDelete()}
                    disabled={saving}
                    className="cursor-pointer rounded-xl border border-ryo-border bg-transparent px-3.5 py-2 text-sm font-medium text-red-300 hover:bg-ryo-hover disabled:opacity-50"
                  >
                    Remover chave
                  </button>
                )}
                <button
                  type="submit"
                  disabled={saving || loading}
                  className="cursor-pointer rounded-xl border-0 bg-ryo-accent px-4 py-2 text-sm font-bold text-ryo-on-accent hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {saving ? "Salvando…" : "Salvar configuração"}
                </button>
              </div>
            </form>

            {feedback && (
              <p
                role="status"
                className={`mt-3 mb-0 text-xs ${feedback.kind === "error" ? "text-red-300" : "text-ryo-accent"}`}
              >
                {feedback.text}
              </p>
            )}
          </section>

          <section aria-labelledby="settings-theme-title">
            <h3
              id="settings-theme-title"
              className="m-0 text-xs font-semibold uppercase tracking-[0.14em] text-ryo-faint"
            >
              Aparência
            </h3>
            <p className="mt-1 mb-3 text-sm text-ryo-muted">
              Escolha entre o tema escuro e o tema claro. A preferência fica salva
              neste dispositivo.
            </p>
            <div className="flex flex-wrap gap-2">
              {(
                [
                  { id: "dark", label: "Escuro", icon: "moon" as const },
                  { id: "light", label: "Claro", icon: "sun" as const },
                ] as const
              ).map((option) => {
                const activeTheme = theme === option.id;
                return (
                  <button
                    key={option.id}
                    type="button"
                    aria-pressed={activeTheme}
                    onClick={() => onThemeChange(option.id)}
                    className={`flex cursor-pointer items-center gap-2 rounded-xl border px-3.5 py-2 text-sm transition-colors ${
                      activeTheme
                        ? "border-ryo-accent bg-ryo-bg font-medium text-ryo-text"
                        : "border-ryo-border text-ryo-muted hover:border-ryo-border-strong hover:text-ryo-text"
                    }`}
                  >
                    <Icon name={option.icon} />
                    {option.label}
                  </button>
                );
              })}
            </div>
          </section>

          <section aria-labelledby="settings-shortcuts-title">
            <h3
              id="settings-shortcuts-title"
              className="m-0 flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.14em] text-ryo-faint"
            >
              <Icon name="keyboard" size={14} />
              Atalhos de teclado
            </h3>
            <dl className="mt-3 grid gap-2 sm:grid-cols-2">
              {SHORTCUTS.map((item) => (
                <div
                  key={item.keys}
                  className="flex items-center justify-between gap-3 rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2"
                >
                  <dt className="m-0 text-xs text-ryo-muted">{item.label}</dt>
                  <dd className="m-0 shrink-0">
                    <kbd className="rounded border border-ryo-border bg-ryo-elevated px-1.5 py-0.5 font-mono text-[0.65rem] text-ryo-text">
                      {item.keys}
                    </kbd>
                  </dd>
                </div>
              ))}
            </dl>
          </section>

          <section
            aria-labelledby="settings-about-title"
            className="rounded-xl border border-ryo-border bg-ryo-bg px-4 py-3"
          >
            <h3
              id="settings-about-title"
              className="m-0 text-xs font-semibold uppercase tracking-[0.14em] text-ryo-faint"
            >
              Sobre
            </h3>
            <p className="mt-1.5 mb-0 text-xs leading-relaxed text-ryo-muted">
              RYO Desktop usa Tauri (Rust) com WebView nativa e um sidecar Python
              local em <span className="font-mono">127.0.0.1</span>. Aprovações de
              ferramentas sensíveis usam o diálogo nativo do sistema.
            </p>
          </section>
        </div>
      </div>
    </div>
  );
}
