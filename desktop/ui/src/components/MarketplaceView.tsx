import { useCallback, useEffect, useState, type FormEvent } from "react";
import type { ApiClient } from "../api/client";
import { errorMessage } from "../api/client";
import type {
  PluginCatalogEntry,
  PluginInstallationResponse,
} from "../api/types";

interface MarketplaceViewProps {
  client: ApiClient | null;
}

const CAPABILITIES = [
  { value: "", label: "Todas" },
  { value: "tools:register", label: "tools:register" },
  { value: "events:subscribe", label: "events:subscribe" },
];

export function MarketplaceView({ client }: MarketplaceViewProps) {
  const [catalog, setCatalog] = useState<PluginCatalogEntry[]>([]);
  const [installed, setInstalled] = useState<PluginInstallationResponse[]>([]);
  const [query, setQuery] = useState("");
  const [capability, setCapability] = useState("");
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const refresh = useCallback(
    async (searchQuery: string, cap: string) => {
      if (!client) {
        setError("não conectado ao backend");
        return;
      }
      setLoading(true);
      setError("");
      try {
        const [nextCatalog, nextInstalled] = await Promise.all([
          client.listPluginsCatalog({
            query: searchQuery,
            capability: cap || undefined,
          }),
          client.listInstalledPlugins(),
        ]);
        setCatalog(nextCatalog);
        setInstalled(nextInstalled);
      } catch (err) {
        setError(errorMessage(err));
      } finally {
        setLoading(false);
      }
    },
    [client],
  );

  useEffect(() => {
    void refresh("", "");
  }, [refresh]);

  function handleSearch(event: FormEvent) {
    event.preventDefault();
    void refresh(query, capability);
  }

  async function runAction(
    pluginId: string,
    action: () => Promise<unknown>,
    successMessage: string,
  ) {
    setBusyId(pluginId);
    setError("");
    setNotice("");
    try {
      await action();
      setNotice(successMessage);
      await refresh(query, capability);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusyId(null);
    }
  }

  function install(entry: PluginCatalogEntry) {
    if (!client) return;
    void runAction(
      entry.id,
      () =>
        client.installPlugin({
          plugin_id: entry.id,
          version: entry.version,
          enable: true,
        }),
      `Plugin ${entry.id} instalado.`,
    );
  }

  function enable(pluginId: string) {
    if (!client) return;
    void runAction(
      pluginId,
      () => client.enablePlugin(pluginId),
      `Plugin ${pluginId} ativado.`,
    );
  }

  function disable(pluginId: string) {
    if (!client) return;
    void runAction(
      pluginId,
      () => client.disablePlugin(pluginId),
      `Plugin ${pluginId} desativado.`,
    );
  }

  function uninstall(pluginId: string) {
    if (!client) return;
    void runAction(
      pluginId,
      () => client.uninstallPlugin(pluginId),
      `Plugin ${pluginId} desinstalado.`,
    );
  }

  return (
    <main className="flex-1 overflow-y-auto p-6">
      <div className="mx-auto max-w-5xl space-y-5">
        <header>
          <h2 className="text-xl font-semibold">Marketplace de plugins</h2>
          <p className="mt-1 text-sm text-ryo-muted">
            Instale, ative e desative plugins validados pelo SDK do RYO.
          </p>
        </header>

        <form
          onSubmit={handleSearch}
          className="flex flex-wrap items-end gap-3 rounded-xl border border-ryo-border bg-ryo-elevated p-4"
        >
          <label className="flex min-w-[220px] flex-1 flex-col gap-1 text-xs text-ryo-muted">
            Buscar plugins
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="nome, tag ou descrição"
              className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-ryo-muted">
            Capacidade
            <select
              value={capability}
              onChange={(event) => setCapability(event.target.value)}
              className="rounded-lg border border-ryo-border bg-ryo-bg px-3 py-2 text-sm text-ryo-text outline-none focus:border-ryo-accent"
            >
              {CAPABILITIES.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <button
            type="submit"
            disabled={loading}
            className="cursor-pointer rounded-lg border-0 bg-ryo-accent px-4 py-2 text-sm font-bold text-[#0b1020] hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-60"
          >
            Buscar
          </button>
        </form>

        {error && (
          <div
            role="alert"
            className="rounded-lg border border-red-800 bg-[#2a1215] px-4 py-3 text-sm text-red-200"
          >
            {error}
          </div>
        )}
        {notice && (
          <p className="rounded-lg border border-emerald-800 bg-[#10261d] px-4 py-3 text-sm text-emerald-200">
            {notice}
          </p>
        )}

        <section aria-label="Catálogo de plugins">
          <h3 className="mb-2 text-base font-semibold">Catálogo</h3>
          {loading && catalog.length === 0 ? (
            <p className="text-sm text-ryo-muted">Carregando plugins…</p>
          ) : catalog.length === 0 ? (
            <p className="text-sm text-ryo-muted">
              Nenhum plugin encontrado no catálogo.
            </p>
          ) : (
            <ul className="grid gap-3 md:grid-cols-2">
              {catalog.map((entry) => (
                <li
                  key={`${entry.id}@${entry.version}`}
                  data-plugin-id={entry.id}
                  data-plugin-version={entry.version}
                  className="flex flex-col gap-2 rounded-xl border border-ryo-border bg-ryo-elevated p-4"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h4 className="text-sm font-semibold">{entry.name}</h4>
                      <p className="font-mono text-xs text-ryo-muted">
                        {entry.id} · v{entry.version}
                      </p>
                    </div>
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[0.68rem] ${
                        entry.compatible
                          ? "border-emerald-700 text-emerald-300"
                          : "border-red-800 text-red-300"
                      }`}
                    >
                      {entry.compatible ? "compatível" : "incompatível"}
                    </span>
                  </div>
                  <p className="text-sm text-ryo-muted">
                    {entry.description || "Sem descrição."}
                  </p>
                  <p className="text-xs text-ryo-muted">
                    Autor: {entry.author || "—"} · Licença:{" "}
                    {entry.license || "—"}
                  </p>
                  {(entry.capabilities?.length ?? 0) > 0 && (
                    <p className="text-xs text-ryo-accent">
                      Capacidades: {entry.capabilities?.join(", ")}
                    </p>
                  )}
                  {(entry.permissions?.length ?? 0) > 0 && (
                    <p className="text-xs text-ryo-muted">
                      Permissões: {entry.permissions?.join(", ")}
                    </p>
                  )}
                  <p className="truncate font-mono text-[0.68rem] text-ryo-muted">
                    {entry.digest}
                  </p>
                  <div className="mt-auto flex items-center gap-2 pt-1">
                    {entry.installed ? (
                      <span className="rounded-md border border-emerald-700 px-2.5 py-1 text-xs text-emerald-300">
                        Instalado
                      </span>
                    ) : (
                      <button
                        type="button"
                        disabled={!entry.compatible || busyId !== null}
                        onClick={() => install(entry)}
                        className="cursor-pointer rounded-md border-0 bg-ryo-accent px-3 py-1.5 text-xs font-bold text-[#0b1020] hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        Instalar
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section aria-label="Plugins instalados">
          <h3 className="mb-2 text-base font-semibold">Instalados</h3>
          {installed.length === 0 ? (
            <p className="text-sm text-ryo-muted">
              Nenhum plugin instalado.
            </p>
          ) : (
            <ul className="space-y-3">
              {installed.map((plugin) => (
                <li
                  key={plugin.plugin_id}
                  data-installed-plugin-id={plugin.plugin_id}
                  className="rounded-xl border border-ryo-border bg-ryo-elevated p-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h4 className="text-sm font-semibold">{plugin.name}</h4>
                      <p className="font-mono text-xs text-ryo-muted">
                        {plugin.plugin_id} · v{plugin.version} ·{" "}
                        {plugin.status}
                      </p>
                      {(plugin.tools?.length ?? 0) > 0 && (
                        <p className="mt-1 text-xs text-ryo-accent">
                          Ferramentas: {plugin.tools?.join(", ")}
                        </p>
                      )}
                      {plugin.error && (
                        <p className="mt-1 text-xs text-red-300">
                          {plugin.error}
                        </p>
                      )}
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {plugin.enabled ? (
                        <button
                          type="button"
                          disabled={busyId !== null}
                          onClick={() => disable(plugin.plugin_id)}
                          className="cursor-pointer rounded-md border border-ryo-border bg-ryo-bg px-3 py-1.5 text-xs text-ryo-text hover:border-ryo-accent disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          Desativar
                        </button>
                      ) : (
                        <button
                          type="button"
                          disabled={busyId !== null}
                          onClick={() => enable(plugin.plugin_id)}
                          className="cursor-pointer rounded-md border border-ryo-border bg-ryo-bg px-3 py-1.5 text-xs text-ryo-text hover:border-ryo-accent disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          Ativar
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={busyId !== null}
                        onClick={() => uninstall(plugin.plugin_id)}
                        className="cursor-pointer rounded-md border border-red-900 bg-transparent px-3 py-1.5 text-xs text-red-300 hover:border-red-500 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        Desinstalar
                      </button>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </main>
  );
}
