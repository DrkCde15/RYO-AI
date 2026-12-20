import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { jsonResponse } from "./test/http";

const USER_INFO = {
  username: "desktop",
  active: true,
  roles: ["admin"],
  permissions: [],
};

function installTauri() {
  const invoke = vi.fn(async (command: string) => {
    if (command === "backend_info") {
      return { base_url: "http://127.0.0.1:4321", token: "desktop-token" };
    }
    throw new Error(`comando inesperado: ${command}`);
  });
  (window as unknown as { __TAURI__?: unknown }).__TAURI__ = {
    core: { invoke },
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/me")) return jsonResponse(USER_INFO);
      throw new Error(`URL inesperada: ${url}`);
    }),
  );
}

async function renderReady() {
  installTauri();
  const user = userEvent.setup();
  render(<App />);
  await waitFor(() =>
    expect(screen.getByRole("status")).toHaveTextContent("conectado · desktop"),
  );
  return user;
}

describe("App comandos e preferências", () => {
  beforeEach(() => {
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it("abre a paleta com Ctrl+K, filtra e alterna o tema", async () => {
    const user = await renderReady();

    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", {
      name: "Paleta de comandos",
    });
    expect(dialog).toBeInTheDocument();

    await user.type(screen.getByLabelText("Buscar comandos"), "tema");
    expect(screen.queryByText("Ir para Marketplace")).toBeNull();
    await user.keyboard("{Enter}");

    await waitFor(() =>
      expect(document.documentElement.dataset.theme).toBe("light"),
    );
    expect(window.localStorage.getItem("ryo.desktop.theme")).toBe("light");
    expect(screen.queryByRole("dialog", { name: "Paleta de comandos" })).toBeNull();
  });

  it("navega pela paleta com as setas e executa o comando selecionado", async () => {
    const user = await renderReady();

    await user.click(screen.getByRole("button", { name: "Abrir paleta de comandos" }));
    await screen.findByRole("dialog", { name: "Paleta de comandos" });
    await user.type(screen.getByLabelText("Buscar comandos"), "modo");
    await user.keyboard("{ArrowDown}{Enter}");

    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Paleta de comandos" })).toBeNull(),
    );
    expect(screen.getByRole("button", { name: "Agente" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("abre preferências com Ctrl+, lista atalhos e fecha com Esc", async () => {
    const user = await renderReady();

    await user.keyboard("{Control>},{/Control}");
    const dialog = await screen.findByRole("dialog", {
      name: "Preferências e atalhos",
    });
    expect(dialog).toBeInTheDocument();
    expect(screen.getByText("Ctrl/⌘ K")).toBeInTheDocument();
    expect(screen.getByText("Ctrl/⌘ B")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Claro" }));
    await waitFor(() =>
      expect(document.documentElement.dataset.theme).toBe("light"),
    );

    await user.keyboard("{Escape}");
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "Preferências e atalhos" }),
      ).toBeNull(),
    );
  });

  it("alterna a barra lateral com Ctrl+B", async () => {
    const user = await renderReady();

    expect(
      screen.getByRole("button", { name: "Recolher barra lateral" }),
    ).toBeInTheDocument();
    await user.keyboard("{Control>}b{/Control}");
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Expandir barra lateral" }),
      ).toBeInTheDocument(),
    );
  });

  it("oferece comandos slash no composer e executa /theme", async () => {
    const user = await renderReady();

    const textarea = screen.getByLabelText("Mensagem");
    await user.type(textarea, "/");
    const menu = await screen.findByRole("listbox", { name: "Comandos slash" });
    expect(menu).toBeInTheDocument();
    expect(screen.getByRole("option", { name: /\/chat/ })).toBeInTheDocument();

    await user.type(textarea, "theme");
    await user.keyboard("{Enter}");

    await waitFor(() =>
      expect(document.documentElement.dataset.theme).toBe("light"),
    );
    expect(textarea).toHaveValue("");
  });

  it("executa /settings pelo composer", async () => {
    const user = await renderReady();

    const textarea = screen.getByLabelText("Mensagem");
    await user.type(textarea, "/settings");
    await user.keyboard("{Enter}");

    await screen.findByRole("dialog", { name: "Preferências e atalhos" });
    expect(textarea).toHaveValue("");
  });
});
