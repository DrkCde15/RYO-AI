import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type {
  AISettingsResponse,
  AISettingsStatus,
  AISettingsUpdateRequest,
} from "../api/types";
import { SettingsDialog } from "./SettingsDialog";

const SETTINGS: AISettingsResponse = {
  providers: [
    {
      name: "groq",
      label: "Groq",
      default_model: "openai/gpt-oss-120b",
      base_url: "https://api.groq.com/openai/v1",
      api_key_env: "API_GROQ",
      configured: true,
    },
    {
      name: "openai",
      label: "OpenAI",
      default_model: "gpt-4o-mini",
      base_url: "https://api.openai.com/v1",
      api_key_env: "OPENAI_API_KEY",
      configured: false,
    },
    {
      name: "custom",
      label: "Personalizado (OpenAI-compatible)",
      default_model: "",
      base_url: "",
      api_key_env: "API_KEY",
      configured: false,
    },
  ],
  active: {
    provider: "groq",
    model_name: "openai/gpt-oss-120b",
    base_url: "https://api.groq.com/openai/v1",
    has_api_key: true,
    api_key_masked: null,
    source: "env",
  },
};

function makeProps(overrides: Partial<Parameters<typeof SettingsDialog>[0]> = {}) {
  return {
    open: true,
    theme: "dark" as const,
    onThemeChange: vi.fn(),
    onLoadAISettings: vi.fn(async () => SETTINGS),
    onSaveAISettings: vi.fn(async (payload: AISettingsUpdateRequest): Promise<AISettingsStatus> => ({
      provider: payload.provider,
      model_name: payload.model_name,
      base_url: payload.base_url ?? null,
      has_api_key: true,
      api_key_masked: "••••5678",
      source: "user",
    })),
    onDeleteAISettings: vi.fn(async () => undefined),
    onClose: vi.fn(),
    ...overrides,
  };
}

describe("SettingsDialog — provedor de IA", () => {
  it("carrega provedores, modelo ativo origem da chave", async () => {
    const props = makeProps();
    render(<SettingsDialog {...props} />);

    await waitFor(() =>
      expect(props.onLoadAISettings).toHaveBeenCalledTimes(1),
    );
    expect(screen.getByRole("combobox", { name: "Provedor de IA" })).toHaveValue("groq");
    expect(screen.getByLabelText("Modelo de IA")).toHaveValue("openai/gpt-oss-120b");
    expect(screen.getByText(/Usando chave configurada no ambiente/i)).toBeInTheDocument();
    expect(screen.getByLabelText("Chave de API")).toHaveAttribute("type", "password");
  });

  it("salva provedor, chave e modelo e nunca mostra a chave digitada", async () => {
    const props = makeProps();
    const user = userEvent.setup();
    render(<SettingsDialog {...props} />);

    await waitFor(() =>
      expect(screen.getByRole("combobox", { name: "Provedor de IA" })).toHaveValue("groq"),
    );
    await user.selectOptions(
      screen.getByRole("combobox", { name: "Provedor de IA" }),
      "openai",
    );
    expect(screen.getByLabelText("Modelo de IA")).toHaveValue("gpt-4o-mini");

    await user.type(screen.getByLabelText("Chave de API"), "sk-secreta-5678");
    await user.click(screen.getByRole("button", { name: "Salvar configuração" }));

    await waitFor(() =>
      expect(props.onSaveAISettings).toHaveBeenCalledWith({
        provider: "openai",
        api_key: "sk-secreta-5678",
        model_name: "gpt-4o-mini",
        base_url: "https://api.openai.com/v1",
      }),
    );
    expect(screen.getByText(/Configuração salva e ativa/i)).toBeInTheDocument();
    expect(screen.getByLabelText("Chave de API")).toHaveValue("");
    expect(screen.queryByDisplayValue("sk-secreta-5678")).toBeNull();
    expect(screen.getByText(/Chave própria ativa/i)).toBeInTheDocument();
    expect(screen.getByText(/••••5678/)).toBeInTheDocument();
  });

  it("valida chave obrigatória e permite remover credenciais do usuário", async () => {
    const userStatus: AISettingsStatus = {
      provider: "groq",
      model_name: "openai/gpt-oss-120b",
      base_url: "https://api.groq.com/openai/v1",
      has_api_key: true,
      api_key_masked: "••••1234",
      source: "user",
    };
    const props = makeProps({
      onLoadAISettings: vi.fn(async () => ({ ...SETTINGS, active: userStatus })),
    });
    const user = userEvent.setup();
    render(<SettingsDialog {...props} />);

    await waitFor(() => expect(screen.getByText(/••••1234/)).toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Salvar configuração" }));
    expect(screen.getByText("Informe uma chave de API.")).toBeInTheDocument();
    expect(props.onSaveAISettings).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Remover chave" }));
    await waitFor(() => expect(props.onDeleteAISettings).toHaveBeenCalledTimes(1));
  });
});
