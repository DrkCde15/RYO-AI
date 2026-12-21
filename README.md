# 🤖 RYO-AI — Assistente Corporativo com IA

Assistente pessoal inteligente com **CLI por texto/voz**, **API REST**, **interface web (Streamlit)**, **RAG**, **RBAC**, **geração de documentos**, **integração GitHub/GitLab**, **análise de código**, **sandbox Docker** e **modelos locais offline**.

---

## 🧠 Stack

| Camada | Tecnologia |
|--------|-----------|
| 🧩 **IA** | Groq / OpenAI / OpenRouter (provedores OpenAI-compatíveis) + **Modelos locais via Hugging Face Transformers** |
| 🖥️ **CLI** | Rich (terminal) + agente ReAct com 30 ferramentas |
| 🌐 **API** | FastAPI + JWT + RBAC |
| 🎨 **Web** | Streamlit (painel interativo) |
| 🖥️ **Desktop** | Tauri v2 (shell Rust) + React 19/TypeScript/Vite/Tailwind + sidecar Python (SSE + diálogo nativo de aprovação) |
| 🗄️ **Banco** | SQLite + ChromaDB (RAG vetorial) |
| 📦 **Sandbox** | Docker (fallback local) para execução de código |
| 🐙 **Integrações** | GitHub REST API + GitLab REST API |
| 🔌 **MCP** | Servidor MCP (Model Context Protocol) com 39 ferramentas autenticadas |
| 🏗️ **Core** | Kernel da plataforma: DI container, event bus, config centralizada, lifecycle de módulos |

---

## ✨ Funcionalidades

### 🏗️ Core Architecture — Kernel da Plataforma

O Core é a fundação da plataforma RYO, responsável por coordenar todos os módulos sem acoplamento direto entre eles.

- **Config centralizada** (`core/config.py`): settings tipadas via pydantic-settings, lê `.env` uma única vez, compatível com `os.getenv()` legado
- **DI Container** (`core/container.py`): `register()` / `resolve()` / `register_factory()` para injeção de dependência sem acoplamento
- **Event Bus** (`core/events.py`): pub/sub síncrono para comunicação entre módulos sem imports diretos
- **Module Lifecycle** (`core/module.py`): classe base `Module(ABC)` com ciclo de vida `init()` → `start()` → `stop()`
- **Exceções estruturadas** (`core/exceptions.py`): 12 tipos de erro do domínio (`ConfigurationError`, `ServiceNotFoundError`, `AIProviderError`, etc.)

```
Container
  ├── settings    (Config tipada)
  ├── event_bus   (Pub/sub interno)
  ├── services    (Qualquer recurso registrado)
  └── modules     (Módulos com lifecycle gerenciado)
```

### 🗣️ Chat com IA
- Chat por **texto** ou **voz** em português
- Contexto do usuário injetado no prompt (nome, área, papéis)
- Suporte a múltiplos provedores (Groq, OpenAI, OpenRouter)
- **Modelos locais offline** via Hugging Face Transformers (Qwen, Llama, etc.)
- **Fallback automático**: se o modelo local falhar, usa API automaticamente
- Credenciais de IA por usuário

### 🎯 Agente Autônomo (ReAct)
- Planeja **5 passos** por tarefa
- **30 ferramentas** disponíveis (CLI) + **39 ferramentas via MCP**: abrir sites, pesquisar, PowerShell, analisar código, GitHub, GitLab, templates, executar código, etc.
- Pede **confirmação** antes de ações sensíveis
- Registra tarefas no banco

### 🤝 Inteligência Multiagente
- Supervisor decompõe objetivos em subtarefas (Code, Research, Data e Automation) com DAG e execução paralela controlada
- Memória compartilhada isolada por usuário/namespace, checkpoints persistentes e retomada sem repetir subtarefas concluídas
- SSE do supervisor em `/api/v1/agent/supervisor/stream`, reutilizando as mesmas aprovações de ferramentas sensíveis do agente

### 📄 RAG — Base de Conhecimento
- Upload de **PDF, DOCX, PPTX, TXT, MD**
- Indexação vetorial via **ChromaDB**
- **Busca semântica** com fallback SQLite
- **Filtro por departamento**: marketing vê só docs de marketing, admin vê tudo

### 🔐 RBAC — Controle de Acesso
| Papel | Acesso |
|-------|--------|
| 👑 **admin** | Tudo |
| 🛠️ **tech** | Tudo exceto admin; GitHub/GitLab |
| 📢 **marketing** | Docs de marketing, templates marketing |
| 💰 **finance** | Docs financeiros, templates finance |
| ⚖️ **legal** | Docs jurídicos, templates legal |
| 👥 **rh** | Docs RH, templates RH |
| 👤 **user** | Próprios documentos, templates genéricos |

### 📝 Geração de Documentos
- **DOCX** (python-docx) com títulos, tabelas, código formatado
- **PDF** (reportlab)
- **PPTX** (python-pptx)
- **Templates por papel**: 6 templates pré-definidos com placeholders

### 🐙 Integração GitHub / GitLab
- Tokens criptografados (Fernet) por usuário
- Listar repositórios/projetos, commits, PRs/MRs, diff
- Restrito ao perfil **tech**

### 🔍 Análise de Código
- Suporte a **30+ extensões** (.py, .js, .ts, .tsx, .java, .go, .rs, .rb, .php, .c, .cpp, .yaml, .tf, etc.)
- Executa linters via PowerShell: **ruff, mypy, pytest, eslint**
- Prompt estruturado: propósito, bugs, sugestões, complexidade
- **Histórico salvo no banco** para consulta posterior

### 🧪 Sandbox de Execução
- Executa código em **Python, JavaScript, TypeScript, Go, Rust, Ruby, PHP**
- Prioriza **Docker** (sandbox isolado); fallback local
- Timeout de 30s
- Requer confirmação do usuário

### 🎤 Comandos de Voz
- Microfone comando `/ouvir`
- Síntese de resposta

### 📋 Agenda
- CRUD completo de tarefas
- Lembretes por data/hora
- Verificação de tarefas atrasadas

### 🔌 Servidor MCP (Model Context Protocol)
- **39 ferramentas** expostas via protocolo MCP
- Compatível com clientes MCP (Claude Desktop, Continue.dev, Cursor, etc.)
- Transporte **stdio** (padrão) ou **SSE** (HTTP)
- Domínios: agenda, sistema, arquivos, web/mídia, software, comunicação, GitHub/GitLab, RAG, documentos, sandbox, análise de código

---

## 🚀 Instalação (simples)

**Um comando** cria o ambiente virtual, instala o necessário e gera um
`SECRET_KEY` automaticamente:

```bash
# Linux / macOS
./setup.sh
```

```powershell
# Windows
.\setup.bat
```

Depois use os comandos:

```bash
ryo              # inicia o agente no terminal (CLI)
ryo-ai           # inicia a interface desktop nativa (Tauri)
```

O `setup.sh` instala os atalhos `ryo` e `ryo-ai` em `~/.local/bin`. No
Windows use `ryo.cmd` / `ryo-ai.cmd` (ou `run.bat`):

```bash
./run.sh api     # http://localhost:8000/docs
./run.sh web     # Streamlit (padrão)
./run.sh mcp
./run.sh test
```

A instalação base **não baixa** PyTorch, modelos do Hugging Face, Chromium,
ChromaDB nem pacotes Windows. Ela instala em segundos e já cobre CLI, API,
painel web, RBAC, MCP, documentos e o fallback SQLite do RAG.

### Recursos opcionais (só se precisar)

| O que você quer | Comando (com o `.venv` ativo) |
|---|---|
| Busca vetorial ChromaDB | `pip install -r requirements-rag.txt` |
| Modelos locais offline (GBs) | `pip install -r requirements-local-models.txt` |
| Automação de navegador/YouTube | `pip install -r requirements-browser.txt` e `python -m playwright install chromium` |
| Voz (microfone/fala) | `pip install -r requirements-voice.txt` |
| Recursos de desktop Windows | `pip install -r requirements-windows.txt` |
| Rodar os testes | `pip install -r requirements-test.txt` |

Sem os extras, a funcionalidade correspondente avisa com mensagem clara em
vez de quebrar a aplicação.

---

## ⚙️ Configuração (.env)

```env
# API Provider
SECRET_KEY=seu_secret_aqui
API_GROQ=sua_chave_groq
MODEL_NAME=openai/gpt-oss-120b
GROQ_BASE_URL=https://api.groq.com/openai/v1
GROQ_TIMEOUT=30
RYO_DB_PATH=ryo.sqlite3
ACCESS_TOKEN_EXPIRE_DAYS=7

# Segurança / infraestrutura
RYO_CORS_ORIGINS=http://localhost:8000,http://127.0.0.1:8000,http://localhost:8501
RYO_MCP_TOKEN=            # JWT da sessao CLI; obrigatorio para clientes MCP externos
MCP_ALLOW_ANONYMOUS=false # apenas desenvolvimento local
SANDBOX_ALLOW_LOCAL=false # execucao local de codigo so com opt-in

# Local Models (Hugging Face Transformers)
USE_LOCAL_MODELS=false          # true para ativar modelos locais
LOCAL_CHAT_MODEL=Qwen/Qwen3-4B-Instruct
LOCAL_CODE_MODEL=Qwen/Qwen2.5-Coder-3B-Instruct
LOCAL_VISION_MODEL=Qwen/Qwen2.5-VL-3B-Instruct
LOCAL_EMBEDDING_MODEL=intfloat/multilingual-e5-small
LOCAL_DEVICE=auto               # auto, cuda, cpu, mps
LOCAL_DTYPE=auto                # auto, float16, bfloat16
LOCAL_MAX_NEW_TOKENS=1024
LOCAL_TEMPERATURE=0.7
FALLBACK_PROVIDER=openrouter    # provedor fallback se o modelo local falhar
```

> **Dica:** Para usar apenas modelos locais (offline total), não configure `API_GROX`/`OPENAI_API_KEY`. O sistema tentará o modelo local primeiro com `USE_LOCAL_MODELS=true` e, se falhar, usará o `FALLBACK_PROVIDER` automaticamente.

---

## 🎮 Como Usar

### CLI (modo clássico)
```powershell
# Usando o comando global:
ryo

# Ou executando o script principal com a flag:
python main.py -cli
```

### MCP Server
```powershell
# Dentro do RYO, digite /mcps para iniciar o servidor MCP (stdio)

# Ou em outro terminal (transporte SSE na porta 8321):
MCP_TRANSPORT=sse MCP_PORT=8321 python -m mcps.server

# Ou instalar como comando para clientes MCP:
mcp install mcps/server.py --name RYO
```

> O servidor MCP exige autenticação. Ao iniciar pelo CLI (`/mcps`), o JWT da
> sessão é herdado automaticamente. Para clientes externos, configure
> `RYO_MCP_TOKEN` com um JWT válido no ambiente do servidor. O parâmetro
> `username` enviado pelo cliente é ignorado; para desenvolvimento local sem
> token, use `MCP_ALLOW_ANONYMOUS=true`.

Comandos no chat:
```
analise o arquivo main.py          → análise de código com linters
analise o código ..                → roteia para o agente (ferramenta analyse_code)
execute print("oi") em python      → sandbox Docker
liste meus repositórios do GitHub  → agente → GitHub
gere um release de imprensa        → agente → template marketing
```

### API REST
```powershell
python -m api.server
# http://localhost:8000 — redireciona para /app
# http://localhost:8000/docs — Swagger
```

### Web (Streamlit)
```powershell
# Terminal 1: API
python -m api.server

# Terminal 2: Streamlit (inicialização automática)
python main.py
```

### Desktop (Tauri)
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

Para abrir diretamente o shell nativo:

```bash
cd desktop/ui && npm install
cd ../..
cd desktop
cargo tauri dev
```

Shell Rust sobe o backend Python como sidecar em `127.0.0.1` (porta dinâmica +
token efêmero), conversa via SSE (`/api/v1/chat/stream`, `/api/v1/agent/stream`)
e usa diálogo nativo para aprovar ferramentas do agente. O frontend é React +
TypeScript + Vite + Tailwind CSS, com tipos gerados de `docs/openapi.json`.
No composer, o botão `+` envia arquivos e imagens para `/api/v1/attachments`
(multipart, allowlist e limite de tamanho) e anexa o contexto às mensagens de
chat/agente. Detalhes, testes (`npm run test:run`) e caminho de empacotamento em
[`desktop/README.md`](desktop/README.md).

### Contratos da API e workers
```bash
# OpenAPI canônico + tipos TypeScript
.venv/bin/python scripts/export_openapi.py
cd desktop/ui && npm run generate:api && npm run check:api

# Contratos workers/v1 (fixtures, Pydantic e Go)
.venv/bin/python -m pytest tests/test_p2_workers_contract.py
cd workers/go && go test ./...
```

### Testes
```powershell
python -m pytest tests/ -v    # backend (unitários, RAG, router, RBAC, API, desktop, contratos)
cd desktop/ui; npm run test:run   # frontend (Vitest + Testing Library)
```

---

## 🧠 Modelos Locais (Hugging Face)

O RYO suporta inferência offline completa usando Transformers + Hugging Face.

### Como funciona

1. O `ModelRouter` mapeia cada tarefa (chat, código, visão, embeddings) para um modelo
2. O `ModelManager` baixa, cacheia e gerencia os modelos automaticamente
3. O `HuggingFaceProvider` gera respostas usando os modelos locais
4. Se o modelo local falhar, o **fallback automático** redireciona para OpenRouter/Groq/OpenAI

### Modelos padrão

| Tarefa | Modelo | Parâmetros |
|--------|--------|------------|
| 💬 Chat | Qwen/Qwen3-4B-Instruct | 4B |
| 💻 Código | Qwen/Qwen2.5-Coder-3B-Instruct | 3B |
| 👁️ Visão | Qwen/Qwen2.5-VL-3B-Instruct | 3B |
| 🔢 Embeddings | intfloat/multilingual-e5-small | 256 |

> Todos os modelos são configuráveis via `.env`. Substitua pelos que preferir.

### Requisitos de hardware

| Modo | RAM | Disco | GPU |
|------|-----|-------|-----|
| CPU (4B) | 8 GB+ | 8 GB | Não necessária |
| GPU (4B) | 4 GB+ | 8 GB | CUDA 6 GB+ VRAM |
| CPU (7B) | 16 GB+ | 14 GB | Não necessária |
| GPU (7B) | 8 GB+ | 14 GB | CUDA 8 GB+ VRAM |

### Uso offline

```powershell
# 1. Configure o .env
USE_LOCAL_MODELS=true
# Não configure API_GROX se quiser 100% offline

# 2. Execute normalmente
python main.py
```

Os modelos são baixados automaticamente na primeira execução e cacheados em `~/.cache/huggingface/hub/`.

### Fallback automático

```
Tenta modelo local
  ├── Sucesso → retorna resposta
  └── Erro (falta de RAM, modelo não encontrado, timeout)
       └── Fallback → OpenRouter / Groq / OpenAI
```

O usuário não percebe a troca. Apenas o log registra:
```
[Fallback] Local model failed: CUDA out of memory
[Fallback] Switching to openrouter
```

---

## 🏗️ Estrutura do Projeto

```
C:/
├── main.py                    ← 🖥️ CLI: login, loop de chat, comandos de voz
├── agent.py                   ← 🧠 Agente ReAct (planejador 5 steps)
├── tools.py                   ← 🛠️ 30 ferramentas (site, powershell, github, gitlab, análise, templates, sandbox...)
├── ai_service.py              ← 🤖 Provedor de IA (sistema de prompt com contexto do usuário)
├── cli_design.py              ← 🎨 Componentes Rich (spinners, cores, help)
├── intent_manager.py          ← 🧩 Classificador de intenções via IA
├── memory.py                  ← 🗄️ ORM SQLite legado (usuários, sessões, chat)
├── streamlit_app.py           ← 🌐 Interface web Streamlit
├── optional_deps.py           ← imports opcionais (desktop/Windows)
│
├── desktop/                   ← 🖥️ App Tauri: shell Rust + UI React + sidecar Python
│   ├── ui/                    ← React 19 + TypeScript + Vite + Tailwind (SSE/aprovação)
│   ├── src-tauri/             ← Sidecar, porta/token, CSP, aprovação nativa de tools
│   └── README.md              ← Como rodar, testar e empacotar
│
├── contracts/workers/v1/      ← 📜 JSON Schemas + fixtures dos workers
├── workers/go/                ← 🐹 Módulo Go de contratos workers (structs + testes)
├── docs/openapi.json          ← 🔌 Contrato OpenAPI canônico exportado
│
├── core/                      ← 🏗️ Kernel da plataforma
│   ├── __init__.py             ← init_core(), get_container()
│   ├── config.py               ← Settings tipadas via pydantic-settings
│   ├── container.py            ← DI container (register/resolve)
│   ├── events.py               ← Event bus pub/sub
│   ├── module.py               ← Module(ABC) com lifecycle
│   ├── exceptions.py           ← 13 exceções do domínio
│   ├── database/seed.py        ← seed canônico: papéis, permissões e vínculos
│   └── agent/legacy_adapter.py ← expõe as ferramentas legadas ao agente do core
│
├── api/                       ← 🌍 API REST (FastAPI)
│   ├── server.py              ← Monta app, CORS, static files
│   ├── middleware.py          ← 🔐 JWT + token desktop + RBAC
│   ├── desktop_auth.py        ← Token efêmero e usuário local do sidecar
│   ├── approvals.py           ← Broker de aprovação de ferramentas (SSE)
│   ├── sse.py                 ← Formatação Server-Sent Events
│   ├── static/index.html      ← SPA vanilla fallback (http://localhost:8000/app)
│   └── routes/
│       ├── auth.py            → POST /register, /login
│       ├── chat.py            → POST /chat/stream (SSE)
│       ├── agent.py           → POST /agent/stream, /agent/approvals/{id}
│       ├── attachments.py     → POST /attachments (arquivos e imagens do composer)
│       ├── permissions.py     → CRUD roles, permissions
│       ├── rag.py             → POST /upload, /search; GET /documents
│       ├── documents.py       → POST /docx, /pdf, /pptx, /templates, /templates/generate
│       ├── github.py          → POST /configure, GET /repos
│       └── gitlab.py          → POST /configure, GET /projects
│
├── commands/                  ← ⌨️ Lógica dos comandos da CLI
│   ├── __init__.py            ← Roteador: 20+ regex + intent_manager + agente
│   ├── files.py               ← 📁 Ler/escrever/analisar arquivos (+ código)
│   ├── ai_analysis.py         ← 🌐 Analisar site, imagem
│   ├── agenda.py              ← 📋 CRUD de tarefas
│   ├── communication.py       ← 💬 WhatsApp, e-mail
│   ├── media.py               ← 🎵 YouTube, abrir sites
│   ├── software.py            ← 💻 Instalar/desinstalar apps
│   ├── system_utils.py        ← ⏰ Hora, data, IP, lixo, gravação
│   └── voice.py               ← 🎤 Síntese/reconhecimento de voz
│
├── database/sqlite/           ← 🗄️ Camada SQLite
│   ├── connection.py          ← Pool de conexões
│   ├── schema.py              ← 9 tabelas (roles, permissions, documents, code_analysis, integrations...)
│   └── migrations.py          ← Seed: 8 papéis, 22 permissões
│
├── modules/                   ← 🧩 Módulos de negócio
│   ├── permissions/rbac.py     ← 🔐 RBAC completo
│   ├── audit/logger.py        ← 📝 Log de auditoria
│   ├── rag/
│   │   ├── engine.py          ← ChromaDB (indexar, buscar com filtro department)
│   │   ├── processor.py       ← Extrair PDF/DOCX/PPTX/TXT/MD + chunking
│   │   └── search.py          ← Busca semântica + fallback SQLite
│   ├── documents/
│   │   ├── docx_generator.py  ← Geração DOCX
│   │   ├── pdf_generator.py   ← Geração PDF
│   │   ├── pptx_generator.py  ← Geração PPTX
│   │   ├── template_engine.py ← Templates com placeholders
│   │   └── templates/         ← 6 templates (marketing, rh, finance, legal, tech)
│   ├── code_analysis/         ← Histórico de análises de código
│   ├── attachments/           ← Upload seguro de anexos + contexto para chat/agente
│   └── sandbox/               ← Execução Docker/local de código
│
├── integrations/              ← 🔗 Clientes REST
│   ├── github/client.py       ← GitHubClient (repos, commits, PRs, diff)
│   └── gitlab/client.py       ← GitLabClient (projects, commits, MRs, pipelines)
│
├── mcps/                ← 🔌 MCP Server (40 tools, FastMCP)
│   ├── __init__.py
│   └── server.py              ← Ferramentas: agenda, sistema, GitHub, GitLab, RAG, etc.
│
├── models/                    ← 🧠 Modelos locais (Hugging Face)
│   ├── base.py                ← Classe abstrata BaseProvider
│   ├── hf_provider.py         ← HuggingFaceProvider (inferência local)
│   ├── manager.py             ← ModelManager (cache + download)
│   ├── router.py              ← ModelRouter (task → modelo)
│   ├── cache.py               ← ModelCache (singleton)
│   └── hardware.py            ← Detecção automática de CPU/GPU
├── api/static/index.html      ← fallback SPA em /app
├── supervisord.conf           ← supervisor: API + MCP no Docker
├── launcher.py                ← Implementação dos comandos ryo e ryo-ai
├── ryo / ryo-ai               ← Atalhos: CLI e interface desktop
├── setup.sh / setup.bat       ← instalacao em um comando
├── run.sh / run.bat           ← atalhos cli/api/web/mcp/test
├── requirements.txt           ← instalacao base (leve)
├── requirements-*.txt         ← extras opcionais (rag, modelos, browser, voz, testes, Windows)
├── tests/                     ← ✅ Testes (pytest: core, segurança, API, desktop, contratos)
├── chroma_db/                 ← 🗄️ Persistência ChromaDB (gitignored)
├── uploads/                   ← 📤 Uploads da API
├── output/                    ← 📥 Documentos gerados
└── pyproject.toml             ← 📦 Dependências
```

---

## 🧭 Fluxo de Dados

```
                    ┌──────────────┐
                    │   👤 VOCÊ    │
                    └──┬───────┬───┘
               CLI ou  │       │  Web (Streamlit)
                       │       │
                       ▼       ▼
               ┌────────────────────────┐
               │   main.py / api.server │
               └───────────┬────────────┘
                           │
               ┌───────────▼────────────┐
               │    core/ (Kernel)      │ ← 🏗️ Novo
               │  init_core()           │
               │  Container, EventBus,  │
               │  Config tipada         │
               └───────────┬────────────┘
                           │
               ┌───────────▼────────────┐
               │  agent.py / tools.py   │ ← 🤖 ReAct
               │  (5 steps, 30 tools)   │
               └───────────┬────────────┘
                           │ chama ferramentas
                           ▼
               ┌──────────────────────┐
               │   tools.py           │ ← 🛠️ 30 ferramentas
               │   (c/ RBAC)          │
               └──┬──────────────┬────┘
                  │              │
          ┌───────▼────┐  ┌─────▼──────────┐
          │ Módulos    │  │  Integrações   │
          │ internos   │  │  GitHub/GitLab │
          └───────┬────┘  └─────┬──────────┘
                  │              │
          ┌───────▼──────────────▼──────┐
          │   SQLite + ChromaDB         │
          └─────────────────────────────┘
```

---

## 📊 APIs Disponíveis

| Método | Rota | Descrição |
|--------|------|-----------|
| `POST` | `/api/v1/auth/register` | Criar conta |
| `POST` | `/api/v1/auth/login` | Login (retorna JWT) |
| `POST` | `/api/v1/rag/upload` | Upload de documento |
| `POST` | `/api/v1/attachments` | Upload de anexo do composer (documentos e imagens, multipart) |
| `POST` | `/api/v1/rag/search` | Busca semântica |
| `GET` | `/api/v1/rag/documents` | Listar documentos (filtrados por role) |
| `POST` | `/api/v1/documents/docx` | Gerar DOCX |
| `POST` | `/api/v1/documents/pdf` | Gerar PDF |
| `POST` | `/api/v1/documents/pptx` | Gerar PPTX |
| `GET` | `/api/v1/documents/templates` | Listar templates (por role) |
| `POST` | `/api/v1/documents/templates/generate` | Gerar de template |
| `POST` | `/api/v1/github/configure` | Salvar token GitHub |
| `GET` | `/api/v1/github/repos` | Listar repositórios |
| `POST` | `/api/v1/gitlab/configure` | Salvar token GitLab |
| `GET` | `/api/v1/gitlab/projects` | Listar projetos |
| `POST` | `/api/v1/agent/supervisor/stream` | Supervisor multiagente via SSE (subtarefas, aprovações e retomada) |
| `GET` | `/health` | Health check |

---

## 🔒 Segurança

- **Senhas**: hash bcrypt (com migração automática de SHA-256 legado)
- **Tokens GitHub/GitLab e credenciais de IA**: criptografados com Fernet
- **JWT**: expiração configurável (padrão 7 dias); `SECRET_KEY` é obrigatória
- **RBAC**: 8 papéis, 22 permissões e 97 vínculos semeados automaticamente; primeiro usuário recebe `admin`, os seguintes `user`; verificação em rotas e ferramentas
- **Propriedade de documentos**: usuários comuns veem apenas seus documentos; admin vê todos
- **Templates**: restritos ao departamento do papel
- **MCP**: exige `RYO_MCP_TOKEN` (JWT); o parâmetro `username` do cliente é ignorado
- **CORS**: origens explícitas via `RYO_CORS_ORIGINS`; o shell Tauri (`tauri://localhost`, `*.tauri.localhost`) e o Vite dev (`localhost:5173`/`127.0.0.1:5173`) são permitidos automaticamente
- **Confirmação**: toda ação sensível requer `SIM` do usuário
- **Sandbox**: Docker com `--network none`, limites de CPU/memória/pids e `no-new-privileges`; execução local exige `SANDBOX_ALLOW_LOCAL=true`

---

## 🧪 Testes

```powershell
python -m pytest tests/ -v
```

100+ testes cobrindo:
- ✅ Autenticação (registro, login, duplicatas, JWT e sessões)
- ✅ RBAC (seed de papéis/permissões, herança por papel, first-admin)
- ✅ Segurança (propriedade de documentos, templates por departamento, MCP, sandbox)
- ✅ Core (container, event bus, agent, AI gateway, knowledge, workflow)
- ✅ Portabilidade (imports sem dependências de desktop/Windows)
- ✅ API (TestClient — requer `fastapi`/`httpx` instalados)

---

## 👨‍💻 Autor

**Julio Cesar**  
📧 [jcesarsantana215@gmail.com](mailto:jcesarsantana215@gmail.com)  
🔗 [linkedin.com/in/julio-santana-ads](https://www.linkedin.com/in/julio-santana-ads/)
