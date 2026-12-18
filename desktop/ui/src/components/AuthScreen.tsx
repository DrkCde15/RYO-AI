import { useState, type FormEvent } from "react";
import { errorMessage } from "../api/client";

interface AuthScreenProps {
  onLogin: (username: string, password: string) => Promise<void>;
  onRegister: (username: string, password: string) => Promise<void>;
}

type AuthMode = "login" | "register";

export function AuthScreen({ onLogin, onRegister }: AuthScreenProps) {
  const [mode, setMode] = useState<AuthMode>("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedUser = username.trim();
    if (!trimmedUser || !password) {
      setError("Informe usuário e senha");
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      if (mode === "login") {
        await onLogin(trimmedUser, password);
      } else {
        await onRegister(trimmedUser, password);
      }
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  function toggleMode() {
    setMode((current) => (current === "login" ? "register" : "login"));
    setError(null);
  }

  return (
    <div className="flex h-screen items-center justify-center bg-ryo-bg p-6">
      <div className="w-full max-w-sm rounded-2xl border border-ryo-border bg-ryo-elevated p-7 shadow-xl">
        <div className="mb-5 flex items-center gap-3">
          <span
            aria-hidden="true"
            className="grid h-10 w-10 place-items-center rounded-xl bg-gradient-to-br from-ryo-accent to-violet-400 text-lg font-extrabold text-[#0b1020]"
          >
            R
          </span>
          <div>
            <h1 className="m-0 text-lg font-semibold tracking-wide">RYO</h1>
            <p className="m-0 text-xs text-ryo-muted">
              {mode === "login"
                ? "Entre para continuar"
                : "Crie sua conta para continuar"}
            </p>
          </div>
        </div>

        <form className="flex flex-col gap-3" onSubmit={handleSubmit}>
          <label className="flex flex-col gap-1.5 text-xs text-ryo-muted">
            Usuário
            <input
              type="text"
              autoComplete="username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              className="rounded-xl border border-ryo-border bg-ryo-bg px-3.5 py-2.5 text-sm text-ryo-text outline-none focus:border-ryo-accent"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-xs text-ryo-muted">
            Senha
            <input
              type="password"
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              className="rounded-xl border border-ryo-border bg-ryo-bg px-3.5 py-2.5 text-sm text-ryo-text outline-none focus:border-ryo-accent"
            />
          </label>

          {error && (
            <p role="alert" className="m-0 text-sm text-red-400">
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="cursor-pointer rounded-xl border-0 bg-ryo-accent px-4 py-2.5 font-bold text-[#0b1020] hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {submitting
              ? "Aguarde…"
              : mode === "login"
                ? "Entrar"
                : "Criar conta"}
          </button>
        </form>

        <button
          type="button"
          onClick={toggleMode}
          className="mt-4 w-full cursor-pointer border-0 bg-transparent text-xs text-ryo-muted underline underline-offset-2 hover:text-ryo-text"
        >
          {mode === "login" ? "Criar uma conta" : "Já tenho conta"}
        </button>
      </div>
    </div>
  );
}
