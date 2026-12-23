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

export interface SelectedAttachmentFile {
  name: string;
  size: number;
  mime_type: string;
  data_base64: string;
  error?: string | null;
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

function isSelectedAttachmentFile(value: unknown): value is SelectedAttachmentFile {
  if (value === null || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  return (
    typeof candidate.name === "string" &&
    typeof candidate.size === "number" &&
    typeof candidate.mime_type === "string" &&
    typeof candidate.data_base64 === "string"
  );
}

export function decodeBase64ToBytes(base64: string): Uint8Array {
  const binary = window.atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

export function selectedFileToFile(item: SelectedAttachmentFile): File {
  const bytes = item.data_base64 ? decodeBase64ToBytes(item.data_base64) : new Uint8Array(0);
  const buffer = new ArrayBuffer(bytes.byteLength);
  new Uint8Array(buffer).set(bytes);
  return new File([buffer], item.name, {
    type: item.mime_type || "application/octet-stream",
  });
}

export async function selectFiles(
  invoke: InvokeFn,
): Promise<SelectedAttachmentFile[]> {
  const result = await invoke("select_files");
  if (!Array.isArray(result)) {
    throw new Error("Resposta inválida de select_files");
  }
  return result.filter(isSelectedAttachmentFile);
}
