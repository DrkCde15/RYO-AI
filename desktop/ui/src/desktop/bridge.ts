// Ponte com o shell Tauri. Fora do Tauri (navegador/dev web), o app usa login
// normal via API e window.confirm como fallback da aprovação de ferramentas.

export interface BackendInfo {
  base_url: string;
  token: string;
}

export interface BackendStatus {
  managed: boolean;
  process_alive: boolean | null;
  base_url: string;
}

export interface AppInfo {
  name: string;
  version: string;
  os: string;
  arch: string;
}

type InvokeFn = (
  command: string,
  args?: Record<string, unknown>,
) => Promise<unknown>;

interface TauriGlobal {
  __TAURI__?: {
    core?: {
      invoke?: InvokeFn;
    };
  };
}

export function getTauriInvoke(): InvokeFn | null {
  const tauri = (window as unknown as TauriGlobal).__TAURI__;
  const invoke = tauri?.core?.invoke;
  return typeof invoke === "function" ? invoke : null;
}

function isBackendInfo(value: unknown): value is BackendInfo {
  if (value === null || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  return (
    typeof candidate.base_url === "string" &&
    typeof candidate.token === "string"
  );
}

export async function fetchBackendInfo(invoke: InvokeFn): Promise<BackendInfo> {
  const info = await invoke("backend_info");
  if (!isBackendInfo(info)) {
    throw new Error("Resposta inválida de backend_info");
  }
  return info;
}

export async function fetchBackendStatus(
  invoke: InvokeFn,
): Promise<BackendStatus> {
  return (await invoke("backend_status")) as BackendStatus;
}

export async function fetchAppInfo(invoke: InvokeFn): Promise<AppInfo> {
  return (await invoke("app_info")) as AppInfo;
}

export function toolConfirmationPrompt(tool: string, args: unknown): string {
  return `A ferramenta "${tool}" quer executar:\n\n${JSON.stringify(args, null, 2)}`;
}

export async function confirmTool(
  tool: string,
  args: Record<string, unknown>,
  invoke: InvokeFn | null = getTauriInvoke(),
  confirmFn: (message: string) => boolean = (message) => window.confirm(message),
): Promise<boolean> {
  if (invoke) {
    try {
      return Boolean(await invoke("confirm_tool", { tool, args }));
    } catch (err) {
      console.error("Falha no diálogo nativo:", err);
    }
  }
  return confirmFn(toolConfirmationPrompt(tool, args));
}
