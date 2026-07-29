# 🤖 RYO-AI — Assistente Corporativo com IA

Assistente pessoal inteligente com **CLI por texto/voz**, **API REST**, **interface web (Streamlit)**, **RAG**, **RBAC**, **geração de documentos**, **integração GitHub/GitLab**, **análise de código**, **sandbox Docker** e **modelos locais offline**.

---

## 🧠 Stack

| Camada | Tecnologia |
|--------|-----------|
| 🧩 **IA** | Groq / OpenAI / OpenRouter (provedores OpenAI-compatíveis) + **Modelos locais via Hugging Face Transformers** |
| 🖥️ **CLI** | Rich (terminal) + agente ReAct com 18 ferramentas |
| 🌐 **API** | FastAPI + JWT + RBAC |
| 🎨 **Web** | Streamlit (painel interativo) |
| 🗄️ **Banco** | SQLite + ChromaDB (RAG vetorial) |
| 📦 **Sandbox** | Docker (fallback local) para execução de código |
| 🐙 **Integrações** | GitHub REST API + GitLab REST API |
| 🔌 **MCP** | Servidor MCP (Model Context Protocol) com 40 ferramentas |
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
- **18 ferramentas** disponíveis (CLI) + **40 ferramentas via MCP**: abrir sites, pesquisar, PowerShell, analisar código, GitHub, GitLab, templates, executar código, etc.
- Pede **confirmação** antes de ações sensíveis
- Registra tarefas no banco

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
- **40 ferramentas** expostas via protocolo MCP
- Compatível com clientes MCP (Claude Desktop, Continue.dev, Cursor, etc.)
- Transporte **stdio** (padrão) ou **SSE** (HTTP)
- Domínios: agenda, sistema, arquivos, web/mídia, software, comunicação, GitHub/GitLab, RAG, documentos, sandbox, análise de código

---

## 🚀 Instalação

### 1. Ambiente virtual
```powershell
python -m venv .venv
.\.venv\Scripts\activate
```

### 2. Dependências

```powershell
# Dependências base
pip install -r requirements.txt

# (Opcional) GPU para modelos locais - instale o PyTorch com CUDA
# pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu121
```

### 3. Navegador (Playwright) — opcional
```powershell
python -m playwright install chromium
```

---

## ⚙️ Configuração (.env)

```env
# API Provider
SECRET_KEY=seu_secret_aqui
API_GROQ=sua_chave_groq
MODEL_NAME=groq/compound-mini
GROQ_BASE_URL=https://api.groq.com/openai/v1
GROQ_TIMEOUT=30
RYO_DB_PATH=ryo.sqlite3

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
# Usando o executável global instalado:
ryo-ai

# Ou executando o script principal com a flag:
python main.py -cli
```

### MCP Server
```powershell
# Dentro do RYO, digite /mcps para iniciar o servidor MCP (stdio)

# Ou em outro terminal (transporte SSE na porta 8321):
mcp run mcps/server.py --port 8321

# Ou instalar como comando para clientes MCP:
mcp install mcps/server.py --name RYO
```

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

### Testes
```powershell
python -m pytest tests/ -v    # 40 testes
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
├── tools.py                   ← 🛠️ 18 ferramentas (site, powershell, github, gitlab, análise, templates, sandbox...)
├── ai_service.py              ← 🤖 Provedor de IA (sistema de prompt com contexto do usuário)
├── cli_design.py              ← 🎨 Componentes Rich (spinners, cores, help)
├── intent_manager.py          ← 🧩 Classificador de intenções via IA
├── memory.py                  ← 🗄️ ORM SQLite legado (usuários, sessões, chat)
├── streamlit_app.py           ← 🌐 Interface web Streamlit
│
├── core/                      ← 🏗️ Kernel da plataforma
│   ├── __init__.py             ← init_core(), get_container()
│   ├── config.py               ← Settings tipadas via pydantic-settings
│   ├── container.py            ← DI container (register/resolve)
│   ├── events.py               ← Event bus pub/sub
│   ├── module.py               ← Module(ABC) com lifecycle
│   └── exceptions.py           ← 12 exceções do domínio
│
├── api/                       ← 🌍 API REST (FastAPI)
│   ├── server.py              ← Monta app, CORS, static files
│   ├── middleware.py          ← 🔐 JWT + RBAC (get_current_user, require_permission)
│   ├── static/index.html      ← SPA vanilla fallback (http://localhost:8000/app)
│   └── routes/
│       ├── auth.py            → POST /register, /login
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
├── tests/                     ← ✅ 40 testes (pytest)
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
               │  (5 steps, 18 tools)   │
               └───────────┬────────────┘
                           │ chama ferramentas
                           ▼
               ┌──────────────────────┐
               │   tools.py           │ ← 🛠️ 18 ferramentas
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
| `GET` | `/health` | Health check |

---

## 🔒 Segurança

- **Senhas**: hash com algoritmo seguro
- **Tokens GitHub/GitLab**: criptografados com Fernet
- **JWT**: com expiração configurável
- **RBAC**: 8 papéis, 22 permissões, verificação em cada rota e ferramenta
- **Confirmação**: toda ação sensível requer `SIM` do usuário
- **Sandbox**: execução de código em Docker (isolamento) com timeout

---

## 🧪 Testes

```powershell
python -m pytest tests/ -v
```

40 testes cobrindo:
- ✅ Autenticação (registro, login, duplicatas)
- ✅ RBAC (criar papéis, atribuir, verificar permissões)
- ✅ RAG (extração de texto, chunking, engine)
- ✅ Documentos (geração DOCX, PDF, PPTX)
- ✅ Integrações (GitHubClient, GitLabClient)

---

## 👨‍💻 Autor

**Julio Cesar**  
📧 [jcesarsantana215@gmail.com](mailto:jcesarsantana215@gmail.com)  
🔗 [linkedin.com/in/julio-santana-ads](https://www.linkedin.com/in/julio-santana-ads/)
