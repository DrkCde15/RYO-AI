# RYO Desktop (Tauri + React/TypeScript + Python sidecar)

Fatia vertical do app desktop: shell nativo em **Rust (Tauri v2)** + interface
**React 19 + TypeScript + Vite + Tailwind CSS 4** na WebView + backend
**Python (FastAPI)** como sidecar local.

```
desktop/
├── ui/                      # Frontend React + TS + Vite + Tailwind CSS 4
│   ├── src/                 # App, componentes, cliente SSE/API e bridge Tauri
│   ├── src/api/schema.d.ts  # Tipos gerados de docs/openapi.json
│   ├── index.html
│   ├── package.json
│   └── vite.config.ts       # base "./", outDir "dist", proxy de dev
├── src-tauri/               # Shell Rust: sidecar, porta/token, diálogo nativo
│   ├── src/main.rs
│   ├── tauri.conf.json
│   ├── capabilities/default.json
│   └── icons/
└── sidecar_entry.py         # Entry point para empacotar o backend (PyInstaller etc.)
```

## Como funciona

1. O Rust escolhe uma porta livre em `127.0.0.1` e gera um token efêmero.
2. Sobe `.venv/bin/python -m api.server` (ou `<repo>/.venv/Scripts/python.exe` no
   Windows) com:
   - `RYO_API_HOST=127.0.0.1`
   - `RYO_API_PORT=<porta>`
   - `RYO_DESKTOP_TOKEN=<token>`
   - `RYO_DESKTOP_USER=desktop`
   - `SQLITE_DB_PATH=<app_data_dir>/ryo.sqlite3`
3. Aguarda a porta aceitar conexão (o processo morre e é reiniciado do zero a
   cada abertura do app; o log fica em `<app_data_dir>/logs/sidecar.log`).
4. A UI obtém `base_url` + token via `invoke("backend_info")` e conversa direto
   com o FastAPI usando `Authorization: Bearer <token>`.
5. Ao fechar o app (`RunEvent::Exit`), o Rust mata o sidecar.

Comandos Tauri expostos ao frontend (`invoke_handler`):

| Comando | Retorno | Uso |
|---|---|---|
| `backend_info` | `{ base_url, token }` | Bootstrap autenticado do sidecar |
| `backend_status` | `{ managed, process_alive, base_url }` | Diagnóstico do processo, sem expor token |
| `app_info` | `{ name, version, os, arch }` | Metadados para suporte/diagnóstico |
| `confirm_tool` | `bool` | Diálogo nativo de aprovação de ferramenta sensível |

O FastAPI em modo desktop (`api/desktop_auth.py`):

- reconhece o token efêmero sem JWT e mapeia para o usuário local;
- cria o usuário `desktop` na primeira execução com papel `admin`;
- expõe os endpoints novos:
  - `POST /api/v1/chat/stream` — chat com streaming SSE (`start`, `token`, `done`, `error`);
  - `POST /api/v1/agent/stream` — agente autônomo via SSE; quando uma tool
    pede confirmação emite `approval_request`;
  - `POST /api/v1/agent/approvals/{approval_id}` — resolve a aprovação;
  - `POST /api/v1/attachments` — upload multipart de anexos do composer
    (arquivos e imagens) com RBAC `chat:send`, allowlist, limite de tamanho e
    vínculo ao usuário; o id retornado é enviado em `attachment_ids` no chat e
    no agente.

A UI chama `invoke("confirm_tool", { tool, args })` para exibir o **diálogo
nativo do sistema operacional** (Rust/plugin dialog) antes de responder a
aprovação ao Python. Fora do Tauri (navegador/dev), o app usa login/registro
normal via `/api/v1/auth/login` e `/api/v1/auth/register`, guarda o token em
`localStorage` (`ryo.desktop.token`) e usa `window.confirm` como fallback.

## Segurança da WebView

`src-tauri/tauri.conf.json` usa:

- `frontendDist: "../ui/dist"` com `base: "./"` no Vite (assets locais
  embutidos no protocolo customizado do Tauri);
- `beforeDevCommand`/`beforeBuildCommand` executando `npm run dev`/`npm run
  build` em `../ui`;
- CSP restritiva (`app.security.csp`): `default-src 'self'`, `script-src
  'self'`, `style-src 'self' 'unsafe-inline'`, `img-src 'self' data: blob:`,
  `object-src 'none'`, `base-uri 'self'`, `form-action 'self'` e `connect-src`
  limitado ao IPC do Tauri e a `127.0.0.1`/`localhost` (backend local);
- `devCsp` equivalente para o servidor Vite com HMR (`ws://localhost:*`),
  também sem `unsafe-eval`;
- `freezePrototype: true` e `withGlobalTauri: true` (necessário para a bridge
  atual via `window.__TAURI__.core.invoke`).

O backend aceita automaticamente as origens do shell Tauri (`tauri://localhost`,
`http://tauri.localhost`, `https://tauri.localhost`) e do Vite dev
(`http://localhost:5173`/`http://127.0.0.1:5173`), sem depender do valor de
`RYO_CORS_ORIGINS` no `.env`; as rotas continuam protegidas por token efêmero ou
JWT.

## Rodar em desenvolvimento

Atalho recomendado:

```bash
ryo-ai
```

O comando `ryo-ai` inicia o app desktop nativo com Tauri (Rust + WebView).
Ele procura Rust/Cargo e o Tauri CLI (`tauri` ou `cargo tauri`) no `PATH` e
nos diretórios usuais (`~/.cargo/bin`, nvm), instala `node_modules` se faltar e
executa `tauri dev`. Se Rust, Tauri CLI ou os pré-requisitos nativos não
estiverem disponíveis, o comando falha com uma mensagem de orientação — ele
**não** sobe backend/Vite nem abre o navegador automaticamente.

Em Linux sem os pacotes `-dev` do sistema, o launcher usa automaticamente um
sysroot local em `~/.local/share/ryo-tauri/sysroot` (ou o caminho indicado em
`RYO_TAURI_SYSROOT`), configurando `PKG_CONFIG_*`, `LIBRARY_PATH` e
`LD_LIBRARY_PATH` apenas para o processo Tauri.

Pré-requisitos:

- Python 3.10+ com `.venv` na raiz do repositório (`./setup.sh`) e dependências base;
- Node.js 20.19+ (ou 22.12+) com npm;
- uma chave de provedor de IA no `.env` da raiz (ex.: `API_GROQ`);
- Rust + Cargo e Tauri CLI v2:
  ```bash
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh
  npm install -g @tauri-apps/cli@^2   # ou: cargo install tauri-cli --version "^2"
  ```
- dependências de sistema do Tauri (Linux): `libwebkit2gtk-4.1-dev`,
  `libgtk-3-dev`, `libayatana-appindicator3-dev`, `librsvg2-dev`, `build-essential`.
  Sem `sudo`, é possível extrair os `.deb`s de desenvolvimento em um sysroot
  local e apontar `RYO_TAURI_SYSROOT` para ele.

Instale as dependências do frontend uma vez:

```bash
cd desktop/ui
npm install
```

Depois, na raiz do repositório:

```bash
cd desktop
cargo tauri dev
```

O Tauri executa automaticamente o Vite em `http://localhost:5173`
(`beforeDevCommand`) e sobe o sidecar Python.

Para desenvolver apenas a UI no navegador, com proxy `/api` → `127.0.0.1:8000`:

```bash
# Terminal 1 (raiz)
.venv/bin/python -m api.server

# Terminal 2
cd desktop/ui
npm run dev
```

Variáveis opcionais lidas pelo Rust:

| Variável | Efeito |
|---|---|
| `RYO_PYTHON` | caminho do interpretador (default: `.venv` do repo, senão `python3`/`python`) |
| `RYO_REPO_ROOT` | raiz do projeto quando o binário roda fora do repo |
| `RYO_DESKTOP_BACKEND_URL` | não sobe sidecar; usa um backend já rodando (ex.: `http://127.0.0.1:8000`) |
| `RYO_DESKTOP_TOKEN` | token esperado quando `RYO_DESKTOP_BACKEND_URL` é usado |

> Em modo `RYO_DESKTOP_BACKEND_URL`, o backend externo também precisa ter sido
> iniciado com o mesmo `RYO_DESKTOP_TOKEN` para aceitar o header.

## Frontend: contratos e testes

Os tipos TypeScript são gerados do contrato OpenAPI canônico:

```bash
# Na raiz, ao mudar rotas/schemas da API:
.venv/bin/python scripts/export_openapi.py

# Em desktop/ui:
npm run generate:api   # regenera src/api/schema.d.ts
npm run check:api      # falha se os tipos estiverem desatualizados
npm run typecheck      # tsc --noEmit
npm run test:run       # Vitest + Testing Library (jsdom)
npm run build          # tsc --noEmit && vite build -> dist/
```

Cobertura atual dos testes de UI: parser/consumo SSE (chunks, CRLF,
multi-linha), cliente da API e erros, bridge Tauri, bootstrap desktop,
chat/agente em SSE, cancelamento com `AbortController`, aprovação/negação via
`confirm_tool`, login/registro no navegador, erros HTTP/SSE, modo offline,
upload de anexos pelo botão `+` (multipart, validação local, prévia de imagem,
remoção, erro/bloqueio e envio de `attachment_ids` em chat/agente), paleta de
comandos (`Ctrl/⌘ K`), comandos slash no composer, atalhos de teclado,
preferências e alternância de tema claro/escuro.

## Provedor, chave de API e modelo em Preferências

`Ctrl/⌘ ,` abre as Preferências com a seção **Provedor de IA**:

- **Provedores**: Groq, OpenAI, OpenRouter e personalizado (OpenAI-compatible,
  com `base_url` obrigatória).
- **Modelo**: campo livre pré-preenchido com o modelo padrão do provedor
  escolhido (`openai/gpt-oss-120b` para Groq, `gpt-4o-mini` para OpenAI/OpenRouter).
- **Chave de API**: campo com opção mostrar/ocultar. A chave é enviada uma
  única vez para `PUT /api/v1/settings/ai`, armazenada criptografada na tabela
  `ai_credentials` do SQLite do backend e **nunca devolvida ao frontend**
  (apenas máscara `••••1234`).
- **Precedência**: as credenciais do usuário têm prioridade sobre as variáveis
  de ambiente (`ProviderRegistry.resolve(username)`), valendo imediatamente
  para `/api/v1/chat/stream` e `/api/v1/agent/stream`.
- **Remoção**: o botão "Remover chave" (`DELETE /api/v1/settings/ai`) volta a
  usar a configuração do ambiente.
- **RBAC**: leitura exige `chat:read`; salvar/remover exige `chat:send`.

Endpoints: `GET`, `PUT` e `DELETE /api/v1/settings/ai` (`api/routes/ai_settings.py`).

## Anexos no composer (`+`)

O botão `+` (ícone `plus`, ao lado do indicador de modo) abre o seletor nativo
de arquivos (`<input type="file" multiple>`) e envia cada arquivo via
`FormData` para `POST /api/v1/attachments` (sem `Content-Type` manual, para o
navegador definir o boundary multipart).

- **Formatos aceitos**: PDF/DOCX/PPTX/TXT/MD/CSV/JSON/LOG/YAML/XML/HTML/CSS/
  JS/JSX/TS/TSX/PY/JAVA/GO/RS/C/CPP/H/SH/SQL e imagens PNG/JPEG/WEBP/GIF/BMP.
- **Limites**: máximo 6 anexos por mensagem na UI (backend aceita até 10 por
  requisição), 20 MB por arquivo (configurável no backend por
  `RYO_ATTACHMENT_MAX_BYTES`); validação local de formato/tamanho e validação
  fail-closed no backend (extensão, tamanho, assinatura/dimensões de imagem via
  Pillow e extração de texto).
- **Chips e prévias**: cada anexo aparece como chip com ícone/nome/tamanho;
  imagens usam prévia `blob:` (permitida pela CSP) revogada ao remover ou
  limpar a conversa. Erros de upload bloqueiam o envio até o anexo ser
  removido.
- **Persistência e contexto**: arquivos são salvos com nome UUID em
  `uploads/attachments` (`RYO_ATTACHMENTS_DIR` sobrescreve) e metadados no
  SQLite (`attachments`), isolados por usuário. No chat, o texto extraído do
  documento é injetado como contexto da última mensagem do usuário; no modo
  agente, o caminho absoluto do anexo é informado no objetivo para uso por
  ferramentas como `analyze_file`.
- **Análise direta sem aprovação**: os caminhos exatos dos anexos validados e
  pertencentes ao usuário são pré-autorizados apenas para leitura
  (`analyze_file`) naquela requisição; o agente analisa o anexo sem abrir
  diálogo de aprovação. Qualquer outro caminho do sistema continua exigindo
  confirmação explícita (`confirm_tool`).
- **Imagens**: `analyze_file` lê metadados reais via Pillow (formato,
  dimensões, modo de cor e EXIF) e os injeta no contexto do chat/agente, com
  instrução explícita para o modelo não inventar conteúdo visual; OCR/análise
  visual não estão habilitados no provedor texto-only atual.

Testes dedicados: `desktop/ui/src/attachments.test.ts`,
`desktop/ui/src/api/client.test.ts`, `desktop/ui/src/App.test.tsx` e
`tests/test_attachments.py`.

## Interface: inspiração no OpenCode

A UI React do RYO Desktop adota padrões de interação inspirados no app desktop
do OpenCode, adaptados ao domínio do RYO:

- **Sidebar de áreas de trabalho**: Conversa, Workflows, Marketplace,
  Agendador e Observabilidade, com colapso (`Ctrl/⌘ B`) e criação de nova
  conversa.
- **Paleta de comandos** (`Ctrl/⌘ K` ou `Ctrl/⌘ Shift P`): navegação por
  seções, busca por palavra-chave, execução de ações de sessão, aparência e
  sistema.
- **Comandos slash no composer** (`/`): menu filtrável com `/chat`, `/agent`,
  `/new`, `/workflows`, `/marketplace`, `/scheduler`, `/observability`,
  `/settings` e `/theme`, navegável por setas/Tab/Enter/Esc.
- **Preferências** (`Ctrl/⌘ ,`): alternância entre temas escuro/claro
  persistida em `localStorage` (`ryo.desktop.theme`) e lista de atalhos.
- **Tokens de cor por tema**: `desktop/ui/src/styles.css` define variáveis
  `--color-ryo-*` para tema escuro e sobrescreve em
  `html[data-theme="light"]`.
- **Top bar contextual**: área ativa, alternância Chat/Agente, busca de
  comandos e indicador de status do backend.

Arquivos dedicados: `desktop/ui/src/components/{Sidebar,CommandPalette,SettingsDialog,icons}.tsx`,
`desktop/ui/src/{navigation,slashCommands}.ts`, e testes em
`desktop/ui/src/App.commands.test.tsx`.

## Testar só o backend desktop (sem Tauri)

```bash
RYO_API_HOST=127.0.0.1 RYO_API_PORT=8765 \
RYO_DESKTOP_TOKEN=token-local RYO_DESKTOP_USER=desktop \
SQLITE_DB_PATH=/tmp/ryo-desktop.sqlite3 \
.venv/bin/python -m api.server

curl -H "Authorization: Bearer token-local" http://127.0.0.1:8765/api/v1/auth/me
```

Testes do contrato desktop (backend + estáticos de Tauri/UI):

```bash
.venv/bin/python -m pytest tests/test_desktop_api.py tests/test_p2_desktop_rust.py
```

A compilação nativa em modo dev foi validada neste ambiente com Rust 1.100.1,
Tauri CLI 2.13.1 e sysroot local em `~/.local/share/ryo-tauri/sysroot`.
`tests/test_p2_desktop_rust.py` continua cobrindo estaticamente configuração,
CSP, comandos registrados e hooks de build, e a UI é validada com
Vitest/TypeScript/Vite.

## Empacotar (próximos passos)

Esta fatia ainda **não** empacota o Python no instalador. Caminho recomendado:

1. Gerar um executável do backend (`desktop/sidecar_entry.py`) com PyInstaller
   ou `python-build-standalone` + `uv`, mantendo dependências pesadas
   (`torch`, `chromadb`, `streamlit`) fora do instalador base.
2. Colocar o executável ao lado do binário do app como `ryo-backend` (o Rust
   já o procura quando não encontra o repositório) ou configurar `externalBin`
   no `tauri.conf.json`.
3. Mover chaves de API do `.env` para o keychain do SO via comando Rust.
4. Assinatura/notarização dos instaladores.
