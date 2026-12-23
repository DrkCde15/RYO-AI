import { describe, expect, it, vi } from "vitest";
import {
  confirmTool,
  decodeBase64ToBytes,
  fetchAppInfo,
  fetchBackendInfo,
  fetchBackendStatus,
  getTauriInvoke,
  selectFiles,
  selectedFileToFile,
  toolConfirmationPrompt,
} from "./bridge";

describe("bridge Tauri", () => {
  it("detecta invoke global apenas quando window.__TAURI__ existe", () => {
    expect(getTauriInvoke()).toBeNull();

    const invoke = vi.fn();
    (window as unknown as { __TAURI__?: unknown }).__TAURI__ = {
      core: { invoke },
    };
    expect(getTauriInvoke()).toBe(invoke);
  });

  it("fetchBackendInfo chama backend_info e valida o retorno", async () => {
    const invoke = vi.fn(async () => ({
      base_url: "http://127.0.0.1:4321",
      token: "tok",
    }));
    await expect(fetchBackendInfo(invoke)).resolves.toEqual({
      base_url: "http://127.0.0.1:4321",
      token: "tok",
    });
    expect(invoke).toHaveBeenCalledWith("backend_info");

    const invalid = vi.fn(async () => ({ base_url: 123 }));
    await expect(fetchBackendInfo(invalid)).rejects.toThrow(
      "Resposta inválida de backend_info",
    );
  });

  it("consulta backend_status e app_info sem expor token", async () => {
    const invoke = vi.fn(async (command: string) => {
      if (command === "backend_status") {
        return {
          managed: true,
          process_alive: true,
          base_url: "http://127.0.0.1:4321",
        };
      }
      if (command === "app_info") {
        return {
          name: "RYO Desktop",
          version: "0.1.0",
          os: "linux",
          arch: "x86_64",
        };
      }
      throw new Error(`comando inesperado: ${command}`);
    });

    const status = await fetchBackendStatus(invoke);
    expect(status).toEqual({
      managed: true,
      process_alive: true,
      base_url: "http://127.0.0.1:4321",
    });
    expect("token" in status).toBe(false);

    await expect(fetchAppInfo(invoke)).resolves.toEqual({
      name: "RYO Desktop",
      version: "0.1.0",
      os: "linux",
      arch: "x86_64",
    });
    expect(invoke).toHaveBeenCalledWith("backend_status");
    expect(invoke).toHaveBeenCalledWith("app_info");
  });

  it("confirmTool usa o diálogo nativo e repassa tool/args", async () => {
    const invoke = vi.fn(async () => true);
    const fallback = vi.fn(() => false);

    const approved = await confirmTool("shell", { cmd: "ls" }, invoke, fallback);

    expect(approved).toBe(true);
    expect(invoke).toHaveBeenCalledWith("confirm_tool", {
      tool: "shell",
      args: { cmd: "ls" },
    });
    expect(fallback).not.toHaveBeenCalled();
  });

  it("confirmTool cai no window.confirm quando invoke falha ou não existe", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    const invoke = vi.fn(async () => {
      throw new Error("dialog indisponível");
    });
    const fallback = vi.fn(() => false);

    const denied = await confirmTool("shell", { cmd: "rm" }, invoke, fallback);
    expect(denied).toBe(false);
    expect(consoleError).toHaveBeenCalled();
    expect(fallback).toHaveBeenCalledWith(
      toolConfirmationPrompt("shell", { cmd: "rm" }),
    );

    const browserFallback = vi.spyOn(window, "confirm").mockReturnValue(true);
    const allowed = await confirmTool("shell", { cmd: "ls" }, null);
    expect(allowed).toBe(true);
    expect(browserFallback).toHaveBeenCalledWith(
      'A ferramenta "shell" quer executar:\n\n{\n  "cmd": "ls"\n}',
    );
  });

  it("selectFiles chama comando nativo e converte payload base64 para File", async () => {
    const payload = [
      {
        name: "relatorio.pdf",
        size: 4,
        mime_type: "application/pdf",
        data_base64: "JVBERg==",
        error: null,
      },
    ];
    const invoke = vi.fn(async (command: string) => {
      if (command === "select_files") return payload;
      throw new Error(`comando inesperado: ${command}`);
    });

    const selected = await selectFiles(invoke);
    expect(invoke).toHaveBeenCalledWith("select_files");
    expect(selected).toEqual(payload);

    expect(Array.from(decodeBase64ToBytes("JVBERg=="))).toEqual([37, 80, 68, 70]);
    const file = selectedFileToFile(selected[0]);
    expect(file.name).toBe("relatorio.pdf");
    expect(file.type).toBe("application/pdf");
    expect(file.size).toBe(4);
  });
});
