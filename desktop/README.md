# RYO Desktop (Tauri + Python sidecar)

Fatia vertical do app desktop: shell nativo em **Rust (Tauri v2)** + interface
web na WebView + backend **Python (FastAPI)** como sidecar local.

```
desktop/
├── ui/                      # Frontend estático (HTML/CSS/JS, sem bundler)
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

O FastAPI em modo desktop (`api/desktop_auth.py`):

- reconhece o token efêmero sem JWT e mapeia para o usuário local;
- cria o usuário `desktop` na primeira execução com papel `admin`;
- expõe os endpoints novos:
  - `POST /api/v1/chat/stream` — chat com streaming SSE (`start`, `token`, `done`, `error`);
  - `POST /api/v1/agent/stream` — agente autônomo via SSE; quando uma tool
    pede confirmação emite `approval_request`;
  - `POST /api/v1/agent/approvals/{approval_id}` — resolve a aprovação.

A UI chama `invoke("confirm_tool", { tool, args })` para exibir o **diálogo
nativo do sistema operacional** (Rust/plugin dialog) antes de responder a
aprovação ao Python.

## Rodar em desenvolvimento

Pré-requisitos:

- Python 3.10+ com `.venv` na raiz do repositório (`./setup.sh`) e dependências base;
- uma chave de provedor de IA no `.env` da raiz (ex.: `API_GROQ`);
- Rust + Cargo e Tauri CLI v2:
  ```bash
  cargo install tauri-cli --version "^2"
  ```
- dependências de sistema do Tauri (Linux): `libwebkit2gtk-4.1-dev`,
  `libgtk-3-dev`, `libayatana-appindicator3-dev`, `librsvg2-dev`, `build-essential`.

Depois, na raiz do repositório:

```bash
cd desktop
cargo tauri dev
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

## Testar só o backend desktop (sem Tauri)

```bash
RYO_API_HOST=127.0.0.1 RYO_API_PORT=8765 \
RYO_DESKTOP_TOKEN=token-local RYO_DESKTOP_USER=desktop \
SQLITE_DB_PATH=/tmp/ryo-desktop.sqlite3 \
.venv/bin/python -m api.server

curl -H "Authorization: Bearer token-local" http://127.0.0.1:8765/api/v1/auth/me
```

## Empacotar (próximos passos)

Esta fatia ainda **não** empacota o Python no instalador. Caminho recomendado:

1. Gerar um executável do backend (`desktop/sidecar_entry.py`) com PyInstaller
   ou `python-build-standalone` + `uv`, mantendo dependências pesadas
   (`torch`, `chromadb`, `streamlit`) fora do instalador base.
2. Colocar o executável ao lado do binário do app como `ryo-backend` (o Rust
   já o procura quando não encontra o repositório) ou configurar `externalBin`
   no `tauri.conf.json`.
3. Mover chaves de API do `.env` para o keychain do SO via comando Rust.
4. Trocar `csp: null` do `tauri.conf.json` por uma CSP restrita e configurar
   assinatura/notarização dos instaladores.

## Testes

```bash
.venv/bin/python -m pytest tests/test_desktop_api.py
```
