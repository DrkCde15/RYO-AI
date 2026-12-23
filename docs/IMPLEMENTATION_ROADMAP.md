# Roadmap de Implementação — RYO AI

Este arquivo é a fonte de verdade do andamento das fases. Status possíveis:
`TODO`, `IN_PROGRESS`, `BLOCKED`, `DONE`.

Regras:

- Uma tarefa só vira `DONE` com código real, testes executados e documentação.
- Dependências externas (credenciais, GPU, toolchain Rust, banco PostgreSQL) são
  registradas como `BLOCKED`, sem impedir tarefas independentes.
- Cada fase termina com relatório de testes e arquivos alterados.

## Fase 0 — Diagnóstico

| ID | Tarefa | Status | Evidência |
|---|---|---|---|
| 0.1 | Inventário do repositório e pontos de entrada | DONE | `docs/DIAGNOSTICO_TECNICO.md` |
| 0.2 | Identificação de riscos críticos | DONE | Seções C1–C9 do diagnóstico |
| 0.3 | Baseline da suíte | DONE | 118 passed, 1 deselected |

## Fase 1 — Consolidação do Core

### 1.1 Agent Runtime único

| ID | Tarefa | Status | Depende de | Evidência |
|---|---|---|---|---|
| 1.1.1 | `AgentRuntime` oficial com estado, contexto e histórico | DONE | — | `core/agent/runtime.py`, alias `agent.py`; `tests/test_p1_agent.py` |
| 1.1.2 | Task Manager e estados persistidos | DONE | 1.1.1 | `core/agent/state.py`, `AgentTaskRepository`; testes de persistência/transições |
| 1.1.3 | Cancellation Manager | DONE | 1.1.1 | `core/agent/cancellation.py`; cancelamento antes/depois do plano e durante execução |
| 1.1.4 | Orchestrator como único ponto de entrada | DONE | 1.1.1 | `core/agent/orchestrator.py` (registro de serviços, tasks, cancelamentos, eventos) |
| 1.1.5 | CLI, API, desktop, MCP e workflows usando o runtime | DONE | 1.1.4 | API/SSE e desktop via `agent_orchestrator`; CLI via shim `agent.py` → orchestrator; workflows via `Executor` seguro; MCP sem execução de agente (usa ACL/RBAC) |
| 1.1.6 | Legacy adapter documentado e desativável | DONE | 1.1.4 | `core/agent/legacy_adapter.py` documenta descontinuação e usa `approved_tools`; `agent.py` legado mantido apenas como fallback transitório |

### 1.2 Segurança de ferramentas

| ID | Tarefa | Status | Depende de | Evidência |
|---|---|---|---|---|
| 1.2.1 | Metadados de risco/permissão/timeout no `ToolSpec` | DONE | — | `core/agent/tool.py` (`RiskLevel`, `ToolSpec`, `ToolExecutionState`) |
| 1.2.2 | Validação de argumentos com JSON Schema/Pydantic | DONE | 1.2.1 | `core/agent/validation.py` com `jsonschema` Draft 2020-12 e validação legada |
| 1.2.3 | Política de autorização por usuário/ferramenta | DONE | 1.2.1 | `core/agent/permissions.py` (RBAC fail-closed, admin opcional, grants do contexto) |
| 1.2.4 | Aprovação explícita; negar por padrão | DONE | 1.2.1 | `core/agent/executor.py`; sem callback ou callback falso/exceção nega; risco HIGH/CRITICAL exige aprovação |
| 1.2.5 | Estados formais de execução | DONE | 1.2.1 | `ToolExecutionState` e `ExecutionRecord.transition`; transições persistidas |
| 1.2.6 | Histórico persistente + idempotência | DONE | 1.2.1 | `core/agent/history.py`, `ToolExecutionRepository`; dedup por usuário/run/passo/args após autorização |
| 1.2.7 | Timeout e cancelamento | DONE | 1.1.3, 1.2.1 | timeout por `ThreadPoolExecutor`; cancelamento cooperativo e por `CancellationManager` |
| 1.2.8 | Integração do adapter legado e workflows | DONE | 1.2.4 | `LegacyToolAdapter`, `core/workflow/executor.py` usando `Executor` seguro |

### 1.3 RAG

| ID | Tarefa | Status | Depende de | Evidência |
|---|---|---|---|---|
| 1.3.1 | Provedor de embeddings real e configurável | DONE | — | `core/knowledge/embedder.py` (`sentence-transformers` configurável + encoder injetável) |
| 1.3.2 | Remover fallback MD5/hash | DONE | 1.3.1 | fallbacks MD5/hash removidos; sem backend há degradação lexical explícita e erro honesto |
| 1.3.3 | Versionamento de embeddings e reindexação | DONE | 1.3.1 | `embedding_version`, `chunk_embeddings`, `/rag/reindex`, `DocumentProcessor.reindex_*`; falhas preservam versão |
| 1.3.4 | BM25 lexical | DONE | — | `core/knowledge/bm25.py` |
| 1.3.5 | Busca híbrida com fusão RRF | DONE | 1.3.4 | `core/knowledge/retrieval.py` (RRF configurável, métricas de degradação) |
| 1.3.6 | Reranker opcional (cross-encoder) | DONE | 1.3.5 | `core/knowledge/reranker.py` (cross-encoder injetável; fallback lexical rotulado) |
| 1.3.7 | Context builder com orçamento e citações | DONE | 1.3.5 | `core/knowledge/context.py` (formato `arquivo#chunk`, limites chars/tokens/chunks) |
| 1.3.8 | Avaliação (recall@k, MRR, nDCG) | DONE | 1.3.5 | `core/knowledge/evaluation.py` |
| 1.3.9 | ACL por usuário/departamento consistente | DONE | 1.3.5 | ACL fail-closed no `RAGService`, `SemanticSearch` e rotas; admin vê todos, filtro opcional de departamento |
| 1.3.10 | Ingestão, deduplicação e metadados | DONE | 1.3.1 | hash de conteúdo normalizado, dedup por usuário, metadados e métricas de ingestão |
| 1.3.11 | Suporte opcional a pgvector | BLOCKED | PostgreSQL/pgvector ausentes no ambiente | interface compatível preparada; integração precisa de instância PostgreSQL |
| 1.3.12 | ChromaDB disponível no ambiente | BLOCKED | `chromadb` não instalado | fallback local SQLite implementado e testado; integração Chroma não validada localmente |

### 1.4 Model Router

| ID | Tarefa | Status | Depende de | Evidência |
|---|---|---|---|---|
| 1.4.1 | Seleção por tarefa/capacidade/disponibilidade | DONE | — | `core/ai/router.py`, `core/ai/provider.py`, `core/ai/registry.py` |
| 1.4.2 | Fallback entre provedores | DONE | 1.4.1 | `ProviderRegistry.resolve_candidates` + ordem de fallback do `ModelRouter` |
| 1.4.3 | Health checks + circuit breaker | DONE | 1.4.1 | `CircuitBreaker` e cache TTL de health checks por provedor/modelo |
| 1.4.4 | Retry com backoff exponencial + jitter | DONE | 1.4.1 | `compute_backoff`, `RetryPolicy`; aplicado no router e no provedor OpenAI-compatible |
| 1.4.5 | Timeouts, concorrência e métricas | DONE | 1.4.1 | timeout por chamada, `ConcurrencyLimiter`, `ProviderMetrics` |
| 1.4.6 | Tokens/custos e cache | DONE | 1.4.5 | `extract_usage`, `estimate_cost`, `ResponseCache` LRU/TTL com clonagem |
| 1.4.7 | Erros de provedor não viram resposta | DONE | — | `BaseProvider.get_response` e gateway propagam `AIProviderError` |
| 1.4.8 | Integração com o AI Gateway | DONE | 1.4.1 | `core/ai/gateway.py` delega ao router preservando `registry.resolve` e status |

### 1.5 Testes da Fase 1

| ID | Tarefa | Status | Evidência |
|---|---|---|---|
| 1.5.1 | Testes de runtime/planejamento/execução | DONE | `tests/test_p1_agent.py` — 51 passed |
| 1.5.2 | Testes de validação/permissão/aprovação | DONE | `tests/test_p1_agent.py` |
| 1.5.3 | Testes de isolamento entre usuários | DONE | ACL RAG e histórico/tarefas por usuário em `tests/test_p1_rag.py`, `tests/test_p1_agent.py` |
| 1.5.4 | Testes de RAG/embeddings/híbrido | DONE | `tests/test_p1_rag.py` — 39 passed |
| 1.5.5 | Testes de router/fallback/circuit breaker | DONE | `tests/test_p1_router.py` — 49 passed |
| 1.5.6 | Suíte completa sem regressões | DONE | `.venv/bin/python -m pytest -q` — **258 passed** |

### Evidências da Fase 1

Arquivos criados:

- Runtime/segurança: `core/agent/runtime.py`, `errors.py`, `validation.py`,
  `permissions.py`, `cancellation.py`, `history.py`, `state.py`,
  `core/database/repositories/tool_execution_repository.py`.
- RAG: `core/knowledge/bm25.py`, `reranker.py`, `metrics.py`, `context.py`,
  `retrieval.py`, `evaluation.py`, `modules/rag/metrics.py`.
- Model Router: `core/ai/resilience.py`, `core/ai/router.py`.
- Testes: `tests/test_p1_agent.py`, `tests/test_p1_rag.py`,
  `tests/test_p1_router.py`.
- Documentação: `docs/DIAGNOSTICO_TECNICO.md`, `docs/IMPLEMENTATION_ROADMAP.md`.

Arquivos modificados relevantes:

- `core/agent/{tool,executor,registry,agent,__init__,orchestrator,legacy_adapter}.py`,
  `core/workflow/{executor,module}.py`, `tools.py`.
- `core/knowledge/{chunker,embedder,vector_store,rag,__init__}.py`,
  `modules/rag/{engine,processor,search,__init__}.py`, `api/routes/rag.py`.
- `core/ai/{provider,openai_compatible,registry,gateway,__init__}.py`.
- `core/config.py`, `core/exceptions.py`, `core/database/{schema,module}.py`,
  `database/sqlite/schema.py`, `tests/test_core_knowledge.py`, `README.md`.

Problemas/pendências conhecidos:

- `sentence-transformers`/`torch` não estão instalados no `.venv`; os caminhos
  reais de embedding são testados com encoder injetado e o modo lexical SQLite
  foi validado. A execução com o modelo real depende da instalação dessas
  dependências/credenciais de modelo.
- `chromadb` e PostgreSQL/pgvector não estão disponíveis localmente (tarefas
  1.3.11/1.3.12 permanecem `BLOCKED`; o armazenamento local SQLite está
  implementado e testado).
- Toolchain Rust/Tauri ausente; compilação nativa do desktop não foi validada
  nesta fase.
- `agent.py` mantém fallback legado somente quando o container/core não está
  disponível; é uma ponte transitória, não uma segunda implementação oficial.

## Fase 2 — Expansão de Linguagens

| ID | Tarefa | Status | Depende de | Evidência |
|---|---|---|---|---|
| 2.1 | Frontend React + TS + Vite + Tailwind | DONE | Fase 1 | `desktop/ui/` (React 19, TS 5.9, Vite 8, Tailwind 4); SSE, chat/agente, aprovação nativa, login web; 28 testes Vitest |
| 2.2 | Contratos OpenAPI + tipos TS gerados | DONE | 1.x | `api/schemas.py`, `api/openapi.py`, `scripts/export_openapi.py`, `docs/openapi.json`, `desktop/ui/src/api/schema.d.ts`; `tests/test_p2_openapi_contract.py` |
| 2.3 | Expansão Rust/Tauri (comandos, CSP, hooks, docs) | DONE | 2.1 | `desktop/src-tauri/{src/main.rs,tauri.conf.json}`, `desktop/ui/src/desktop/bridge.ts`; `tests/test_p2_desktop_rust.py` |
| 2.3.1 | Compilação/execução nativa do binário Tauri | DONE | Toolchain Rust + WebKitGTK | Rust 1.100.1 + Tauri CLI 2.13.1; `cargo check` e `ryo-ai` (Tauri dev) compilaram e executaram `ryo-desktop`, WebView e sidecar Python; bibliotecas `-dev` via sysroot local em `~/.local/share/ryo-tauri/sysroot`; instalador empacotado ainda não validado |
| 2.4 | Contratos de workers Go | DONE | Fase 1 | `contracts/workers/v1/`, `core/workers/`, `workers/go/` (sem serviço Go); `tests/test_p2_workers_contract.py` + `go test ./...` |

### 2.1 Frontend React + TypeScript

- Migração incremental da UI estática (`desktop/ui/app.js`/`styles.css`,
  removidos) para React 19 + TypeScript 5.9 + Vite 8 +
  Tailwind CSS 4 (`@tailwindcss/vite`), preservando a fatia vertical Tauri.
- Funcionalidades preservadas/ampliadas:
  - bootstrap Tauri `invoke("backend_info")` + `GET /api/v1/auth/me`;
  - chat e agente por SSE com parser incremental (chunks, CRLF, multi-linha);
  - cancelamento via `AbortController` com marcação `(cancelado)`;
  - aprovação de ferramentas via diálogo nativo `confirm_tool` (fallback
    `window.confirm`) + `POST /api/v1/agent/approvals/{id}`;
  - fallback de navegador com login/registro, token em
    `localStorage` (`ryo.desktop.token`) e proxy Vite `/api` → `127.0.0.1:8000`;
  - mensagens de erro HTTP/SSE e estado offline explícitos.
- Testes: `src/api/sse.test.ts`, `src/api/client.test.ts`,
  `src/desktop/bridge.test.ts`, `src/App.test.tsx` — 4 arquivos, 28 testes.

### 2.2 Contratos OpenAPI e tipos TypeScript

- `api/schemas.py`: modelos Pydantic canônicos de requests, responses, erros
  (`ErrorResponse`, `ValidationErrorResponse`) e uniões SSE
  (`ChatStreamEvent`, `AgentStreamEvent`).
- Todas as rotas da API e `/health` declaram `response_model`,
  `responses` de erro e, nas rotas SSE, `text/event-stream`; a rota raiz de
  redirecionamento ficou fora do schema (`include_in_schema=False`).
- `api/openapi.py`: registra os modelos SSE em `components.schemas`, remove
  `application/json` vazio das rotas SSE e unifica respostas 422 automáticas
  de `HTTPValidationError` para `ValidationErrorResponse`.
- `scripts/export_openapi.py`: exporta de forma determinística
  `docs/openapi.json` (44 paths, 69 schemas) e suporta `--check`.
- `desktop/ui/src/api/schema.d.ts`: gerado por `openapi-typescript`
  (`npm run generate:api`); `npm run check:api` valida a sincronia.
- `desktop/ui/src/api/types.ts` consome os tipos gerados (`components["schemas"]`).

### 2.3 Expansão Rust/Tauri

- Comandos Tauri adicionais, conservadores e somente leitura:
  - `backend_status` retorna `{ managed, process_alive, base_url }` sem
    expor o token efêmero;
  - `app_info` retorna `{ name, version, os, arch }` para diagnóstico.
- `tauri.conf.json`:
  - `frontendDist: "../ui/dist"`;
  - `beforeDevCommand` (`npm run dev`, cwd `../ui`) e `beforeBuildCommand`
    (`npm run build`, cwd `../ui`);
  - CSP restritiva (`default-src 'self'`, `script-src 'self'`, sem
    `unsafe-eval`, `connect-src` restrito a IPC/loopback) e `devCsp` para HMR;
  - `freezePrototype: true` e `withGlobalTauri: true`.
- Bridge TypeScript atualizada com `fetchBackendStatus` e `fetchAppInfo`.
- `desktop/README.md` atualizado para React/Vite/Tailwind, comandos npm,
  CSP, novos comandos Tauri e limitações de empacotamento.
- Validação estática em `tests/test_p2_desktop_rust.py` (7 testes): JSON de
  configuração, hooks de build, CSP/devCsp, capacidades, ícones, comandos
  registrados, ausência de token no diagnóstico, balanceamento sintático do
  Rust e presença dos comandos na bridge.

### 2.4 Contratos de workers Go

- JSON Schemas oficiais em `contracts/workers/v1/`:
  `job.schema.json`, `result.schema.json`, `heartbeat.schema.json`,
  `cancellation.schema.json` (Draft 2020-12, `additionalProperties: false`).
- Fixtures: 9 válidas e 19 inválidas em `contracts/workers/v1/fixtures/`.
- Módulo Go `workers/go` (sem binário/serviço, apenas contratos):
  `contracts/contracts.go` com structs, decodificação estrita
  (`DisallowUnknownFields`, campos obrigatórios, rejeição de dados extras) e
  validação semântica; `contracts_test.go` cobre todas as fixtures e
  round-trips.
- Python `core/workers/contracts.py`: modelos Pydantic equivalentes,
  `load_schema` e `validate_payload` via `jsonschema` Draft 2020-12 com
  verificador de `date-time`; `tests/test_p2_workers_contract.py` valida
  schemas, fixtures, paridade Go ↔ JSON Schema ↔ Pydantic e regras
  semânticas (43 testes).

### Evidências da Fase 2

Arquivos criados:

- Frontend: `desktop/ui/package.json`, `package-lock.json`, `tsconfig.json`,
  `vite.config.ts`, `index.html`, `src/main.tsx`, `src/App.tsx`,
  `src/styles.css`, `src/types.ts`, `src/api/{client,sse,types,schema.d.ts}`,
  `src/components/{AuthScreen,Composer,MessageList,TopBar}.tsx`,
  `src/desktop/bridge.ts`, `src/test/{setup.ts,http.ts}`, testes
  `src/App.test.tsx`, `src/api/{client,sse}.test.ts`,
  `src/desktop/bridge.test.ts`.
- Contratos: `api/schemas.py`, `api/openapi.py`,
  `scripts/export_openapi.py`, `docs/openapi.json`,
  `desktop/ui/src/api/schema.d.ts`.
- Workers: `contracts/workers/v1/*.schema.json`,
  `contracts/workers/v1/fixtures/{valid,invalid}/*.json`,
  `workers/go/go.mod`, `workers/go/contracts/contracts.go`,
  `workers/go/contracts/contracts_test.go`, `core/workers/__init__.py`,
  `core/workers/contracts.py`.
- Testes: `tests/test_p2_openapi_contract.py`,
  `tests/test_p2_desktop_rust.py`, `tests/test_p2_workers_contract.py`.

Arquivos modificados relevantes:

- `api/server.py`, `api/routes/{__init__,auth,chat,agent,permissions,rag,documents,github,gitlab}.py`.
- `desktop/src-tauri/src/main.rs`, `desktop/src-tauri/tauri.conf.json`,
  `desktop/README.md`.
- `requirements.txt` (`jsonschema` explícito para validação de ferramentas e
  contratos de workers).
- `desktop/ui/app.js` e `desktop/ui/styles.css` removidos (substituídos por
  `src/`).

Testes executados:

- `.venv/bin/python -m pytest tests/test_p2_openapi_contract.py tests/test_p2_desktop_rust.py tests/test_p2_workers_contract.py -q` — **58 passed**.
- `cd desktop/ui && npm run typecheck` — ok.
- `cd desktop/ui && npm run test:run` — **4 arquivos, 28 passed**.
- `cd desktop/ui && npm run build` — ok (`dist/index.html`, CSS/JS gerados).
- `cd desktop/ui && npm run check:api` — tipos TS em sincronia.
- `cd workers/go && go test ./...` — `ok github.com/ryo-ai/ryo/workers/contracts`.
- `.venv/bin/python -m pytest -q` — **316 passed**.

Problemas/pendências conhecidos:

- Compilação e execução nativa do binário Tauri não foram validadas
  localmente (sem `cargo`/`rustc`/WebKitGTK); tarefa 2.3.1 permanece
  `BLOCKED` até ambiente com toolchain Rust/Tauri.
- Testes de UI rodam em jsdom com `fetch`/`invoke` simulados; não há teste
  end-to-end com WebView real nem instalador empacotado com sidecar Python.
- O módulo Go contém apenas contratos e validação (por decisão de escopo);
  nenhum worker/serviço Go foi criado.
- O fallback de login no navegador guarda o token JWT em `localStorage`
  (adequado para dev desktop/web local; produção deve preferir cookie
  httpOnly ou keychain do SO).
- `sentence-transformers`/PostgreSQL/ChromaDB continuam indisponíveis no
  ambiente (pendências da Fase 1 permanecem registradas).

## Fase 3 — Inteligência Multiagente

| ID | Tarefa | Status | Depende de | Evidência |
|---|---|---|---|---|
| 3.1 | Supervisor | DONE | Fases 1–2 | `core/agent/supervisor.py` (plano JSON validado, DAG de subtarefas, delegação, resumo final, checkpoints e retomada); `AgentOrchestratorModule.run_supervisor`/`resume_supervisor`; `POST /api/v1/agent/supervisor/stream`; `tests/test_p3_multiagent.py` |
| 3.2 | Code/Research/Data/Automation agents | DONE | 1.1.1, 3.1 | `core/agent/specialists.py` (`AgentRole`, `SpecialistSpec`, `SpecialistRegistry`, `build_specialist`, `CodeAgent`/`ResearchAgent`/`DataAgent`/`AutomationAgent`); escopo de ferramentas por papel via `ToolRegistry.matching()`; `role_instruction`/`agent_role` no `AgentRuntime` |
| 3.3 | Execução paralela controlada | DONE | 1.1.2, 1.1.3 | `core/agent/parallel.py` (`ParallelScheduler` com limite rígido de concorrência, dependências DAG, timeout por subtarefa, cancelamento externo/filho, `continue`/`fail_fast`, ordem determinística) |
| 3.4 | Memória compartilhada e checkpoints | DONE | 3.1, 1.1.2 | `core/agent/shared_memory.py` (isolamento por usuário/namespace, versionamento, limites, snapshot/restore); `core/agent/checkpoints.py` e repositórios SQLite `SharedMemoryRepository`/`CheckpointRepository`; tabelas `shared_memory_entries` e `agent_checkpoints` |

### 3.1 Supervisor e integração no orquestrador

- `Supervisor` descompõe o objetivo em subtarefas por especialista usando
  planejador JSON validado (`parse_supervisor_plan`): rejeita JSON inválido,
  IDs duplicados/inválidos, dependências desconhecidas/auto/cíclicas, agentes
  desconhecidos, objetivos vazios/longos e excesso de subtarefas.
- Delega cada subtarefa a um `SpecialistAgent` real apoiado no `AgentRuntime`
  oficial, com metadados de subtarefa (`subtask_id`, `parent_task_id`,
  `parent_run_id`, `agent_role`) e token de cancelamento filho.
- Executa o DAG pelo `ParallelScheduler`, persiste resultados concluídos na
  memória compartilhada (namespace `task:<task_id>`, chave `result:<id>`),
  salva checkpoints (`plan`, `after:<id>`, `resumed`, `final`) e atualiza a
  tarefa oficial (`planning` → `executing` → `completed`/`failed`/`cancelled`).
- `resume(checkpoint_id, ctx)` valida o dono do checkpoint, restaura o snapshot
  de memória da tarefa e executa apenas subtarefas não concluídas, sem repetir
  as já concluídas nem chamar novamente o planejador; checkpoints de outro
  usuário, ausentes ou inválidos falham de forma fechada sem executar nada.
- `AgentOrchestratorModule` registra `shared_memory`, `shared_memory_store`,
  `checkpoint_manager`, `specialist_registry` e `agent_orchestrator`; expõe
  `run_supervisor`/`resume_supervisor`, `run_supervisor_task`/
  `resume_supervisor_task`, `get_checkpoint`/`list_checkpoints`; propaga
  `cancel_task` para supervisor ativo/cancellation manager e publica
  `Events.SUPERVISOR_RAN`.
- API/SSE: `POST /api/v1/agent/supervisor/stream` com RBAC `agent:execute`,
  validação Pydantic (`SupervisorRequest`), eventos `start`,
  `approval_request`, `done` e `error` descritos por
  `SupervisorStreamEvent`/`SupervisorStreamDoneEvent`/`SupervisorSubtaskInfo`;
  aprovação de ferramentas sensíveis reutiliza o broker e
  `POST /api/v1/agent/approvals/{approval_id}`.

### 3.2 Especialistas

- Papéis `code`, `research`, `data` e `automation` são especificações
  declarativas (`SpecialistSpec`) com instruções próprias e padrões de
  ferramentas de menor privilégio; o runtime recebe apenas um
  `ToolRegistry` restrito, então ferramentas fora do escopo não aparecem no
  prompt nem podem ser executadas.
- Os especialistas herdam validação JSON Schema, RBAC fail-closed, aprovação
  explícita para ferramentas sensíveis, timeout, cancelamento, histórico e
  tarefas persistidas do `AgentRuntime`.
- `AgentRuntime` injeta instrução de papel e contexto compartilhado (via
  `shared_context_provider` no `ToolContext`) nos prompts de planejamento e
  resumo, preservando o comportamento original quando ausentes.

### 3.3 Escalonador paralelo

- `ParallelScheduler` valida IDs/dependências/ciclos antes de executar e
  limita a concorrência a `max_parallel` (teto rígido `HARD_MAX_PARALLEL=8`).
- Subtarefas só iniciam após todas as dependências concluírem; dependentes de
  falha/timeout são marcados `skipped` com motivo.
- Timeout cancela o token filho e marca `timeout`; cancelamento externo
  interrompe o lote, propaga tokens e marca pendentes/em execução como
  `cancelled`.
- Políticas `continue` (independentes seguem) e `fail_fast` (não inicia novas
  após falha/timeout); resultados e eventos são consolidados na thread
  coordenadora em ordem determinística.

### 3.4 Memória compartilhada e checkpoints

- `SharedMemoryStore` isola entradas por usuário e namespace, valida
  identificadores/limites/JSON, versiona escritas (primeira versão 1,
  incremento via SQLite), suporta `snapshot`/`restore` atômicos por namespace
  e formata contexto com limite de caracteres.
- `CheckpointManager` valida tarefa/run/usuário/estado/payload, numera
  sequências monotônicas por tarefa, isola leitura/listagem por dono e usa
  fallback em memória explícito quando o repositório falha.
- Persistência SQLite adicionada ao schema (`shared_memory_entries`,
  `agent_checkpoints`) com repositórios registrados no container; reabertura
  do banco preserva versões, sequências e isolamento entre usuários.

### Evidências da Fase 3

Arquivos criados:

- Agentes: `core/agent/specialists.py`, `core/agent/parallel.py`,
  `core/agent/shared_memory.py`, `core/agent/checkpoints.py`,
  `core/agent/supervisor.py`.
- Repositórios: `core/database/repositories/shared_memory_repository.py`,
  `core/database/repositories/checkpoint_repository.py`.
- Testes: `tests/test_p3_multiagent.py`.

Arquivos modificados relevantes:

- `core/agent/{__init__,cancellation,errors,orchestrator,planner,registry,runtime}.py`,
  `core/database/{schema,module}.py`, `core/events.py`.
- `api/routes/agent.py`, `api/schemas.py`, `docs/openapi.json`,
  `desktop/ui/src/api/{types.ts,schema.d.ts}`.
- `tests/test_p2_openapi_contract.py`.

Testes executados:

- `.venv/bin/python -m pytest tests/test_p3_multiagent.py -q` — **96 passed**.
- `.venv/bin/python -m pytest tests/test_p2_openapi_contract.py -q` — **8 passed**.
- `.venv/bin/python scripts/export_openapi.py --check` — contrato em sincronia
  (45 paths, 74 schemas).
- `.venv/bin/python -m pytest -q` — **412 passed**.
- `cd desktop/ui && npm run typecheck && npm run test:run && npm run build && npm run check:api` — ok (4 arquivos, 28 testes; build Vite ok; tipos em sincronia).
- `cd workers/go && go test ./...` — `ok github.com/ryo-ai/ryo/workers/contracts`.

Problemas/pendências conhecidos:

- A execução paralela é in-process (threads) e os especialistas compartilham o
  mesmo processo/Model Router; não há execução distribuída entre máquinas.
- O endpoint SSE do supervisor expõe `start`, `approval_request`, `done` e
  `error`; eventos intermediários de subtarefa ficam disponíveis no event bus
  interno e no evento `supervisor.ran`, não como SSE dedicado por subtarefa.
- Se o repositório SQLite de checkpoints falhar, o `CheckpointManager` usa
  fallback em memória (perde persistência entre reinícios, mas não quebra a
  execução).
- Compilação nativa Tauri/Rust e WebView real continuam não validadas neste
  ambiente (pendência 2.3.1 permanece `BLOCKED`).
- ChromaDB/PostgreSQL/pgvector/`sentence-transformers` continuam ausentes no
  ambiente (pendências da Fase 1 permanecem registradas).

## Fase 4 — Plataforma Extensível

| ID | Tarefa | Status | Depende de | Evidência |
|---|---|---|---|---|
| 4.1 | Plugin SDK | DONE | Fases 1–2 | `core/plugin/{errors,manifest,sdk,loader,manager,module}.py` (manifesto estrito, semver, capacidades fechadas, RBAC declarado, digest SHA-256, instalação local gerenciada, execução de código fail-closed via `PLUGINS_ALLOW_CODE`, ferramentas namespaced `plugin.<id>.<tool>`, rollback e eventos); plugin builtin `plugins/builtin/text-toolkit/` (`word_count`, `slugify`); `core/database/repositories/plugin_repository.py`; `tests/test_p4_platform.py` |
| 4.2 | Marketplace | DONE | 4.1 | `core/plugin/marketplace.py` (catálogo, busca por query/capacidade, compatibilidade, instalados); rotas `api/routes/plugins.py` (`/plugins/catalog`, `/installed`, `/install`, enable/disable/uninstall) com RBAC e mapeamento de erros; UI `desktop/ui/src/components/MarketplaceView.tsx`; `tests/test_p4_api.py`, `desktop/ui/src/components/Phase4Views.test.tsx` |
| 4.3 | Workflow Builder visual | DONE | 4.1, Fase 1 | `core/workflow/service.py` (normalização, validação de passos/DAG por Kahn, CRUD, execução e histórico); `core/database/repositories/workflow_repository.py`; rotas `api/routes/workflows.py`; UI `desktop/ui/src/components/WorkflowBuilderView.tsx` (canvas com posições absolutas, arestas SVG, arraste, edição de passos, dependências, validação, salvar/executar/excluir e histórico); 48 testes de plataforma + 6 de API |
| 4.4 | Observabilidade/OpenTelemetry | DONE | 4.1 | `core/observability/{tracing,metrics,instrumentation,module}.py` (W3C Trace Context, spans/eventos/status, exportadores JSONL e OTLP/HTTP JSON, métricas Prometheus em memória, cardinalidade limitada, instrumentação de runtime/ferramentas/workflows/event bus/HTTP); `api/observability_middleware.py`; rotas `api/routes/observability.py`; UI `ObservabilityView.tsx`; `tests/test_p4_observability.py`, `tests/test_p4_api.py` |
| 4.5 | Scheduler persistente | DONE | 4.3 | `core/scheduler/{schedule,service,module}.py` (jobs `interval`/`cron`/`once`, parser cron próprio, claim atômico, recuperação de execuções interrompidas, workers, health, API legada preservada); `core/database/repositories/scheduler_repository.py`; tabelas `scheduler_jobs`/`scheduler_job_runs`; rotas `api/routes/scheduler.py`; UI `SchedulerView.tsx`; `tests/test_p4_scheduler.py`, `tests/test_p4_api.py` |

### 4.1 Plugin SDK

- Manifesto validado de forma estrita: ID, versão semver, entrypoint dentro do
  pacote, compatibilidade de plataforma, capacidades fechadas
  (`tools:register`, `events:subscribe`), permissões RBAC declaradas, metadados
  e digest SHA-256 do pacote.
- Instalação em diretório gerenciado (`PLUGINS_DIR`, padrão `plugins_installed`)
  com registro persistido em SQLite, ativação com rollback em caso de falha e
  eventos `PLUGIN_*`.
- Execução de código carregado é fail-closed (`PLUGINS_ALLOW_CODE=true` para
  habilitar); ferramentas são namespaced (`plugin.<id>.<tool>`) e passam pelo
  `ToolRegistry`/RBAC existentes. Plugin builtin `text-toolkit` fornece
  `word_count` e `slugify` reais.

### 4.2 Marketplace

- Catálogo local com busca por texto e capacidade, indicação de compatibilidade
  e estado instalado/ativo.
- API `/api/v1/plugins` com permissões `plugins:read` e `plugins:manage`,
  respostas tipadas e erros canônicos; instalação/ativação/desativação/remoção
  refletem nos recursos do plugin e no catálogo.
- UI Marketplace permite buscar, filtrar por capacidade, instalar plugins
  compatíveis, ativar/desativar e desinstalar, exibindo erros e avisos.

### 4.3 Workflow Builder visual

- `WorkflowService` valida nome, passos, IDs, dependências e ciclos (Kahn)
  antes de persistir ou executar; posições x/y são normalizadas e arredondadas,
  com limites de tentativas e timeout.
- API `/api/v1/workflows` oferece CRUD, validação prévia, execução e histórico
  de execuções, com isolamento por usuário (admin acessa todos).
- UI exibe canvas com grade, nós arrastáveis e arestas de dependência,
  editor de tipo de passo/ferramenta/argumentos JSON/dependências/condição/
  tentativas/timeout, validação, salvamento, execução com resultado detalhado,
  histórico e exclusão.

### 4.4 Observabilidade/OpenTelemetry

- Tracing próprio compatível com W3C Trace Context (`traceparent`) com
  propagação local/remota, spans hierárquicos, atributos, eventos, status e
  exportadores em memória, JSONL e OTLP/HTTP JSON (envio em lote/background).
- Métricas leves em memória para contadores, gauges e histogramas, com limites
  de cardinalidade e renderização Prometheus (`/metrics`).
- Middleware ASGI adiciona `x-trace-id`/`traceparent`, mede requisições HTTP e
  instrumenta runtime de agentes, ferramentas, workflows, event bus e scheduler.
- API `/api/v1/observability` expõe resumo, traces (filtros e detalhe) e
  métricas; UI mostra resumo, traces filtráveis com detalhe de spans/eventos e
  tabela de métricas.

### 4.5 Scheduler persistente

- Tabelas `scheduler_jobs` e `scheduler_job_runs` com agendamentos `interval`,
  `cron` (parser próprio com dia da semana 0–7) e `once`, claim atômico de
  jobs, pool de workers, recuperação de execuções interrompidas e contadores de
  sucesso/falha.
- API `/api/v1/scheduler` oferece CRUD de jobs, execução imediata, histórico de
  execuções e health; validação de workflow e isolamento por usuário;
  `WorkflowScheduler` legado mantido para compatibilidade.
- UI Agendador exibe saúde do serviço, criação de jobs (workflow, intervalo,
  cron ou execução única), lista com executar agora/ativar-desativar/ver
  execuções/remover e histórico de execuções.

### Evidências da Fase 4

Arquivos criados:

- Plugins: `core/plugin/{errors,manifest,sdk,loader,marketplace,manager,module}.py`,
  `plugins/builtin/text-toolkit/{plugin.json,plugin.py}`,
  `core/database/repositories/plugin_repository.py`.
- Workflows: `core/workflow/service.py`,
  `core/database/repositories/workflow_repository.py`.
- Scheduler: `core/scheduler/{errors,schedule,service,module,__init__}.py`,
  `core/database/repositories/scheduler_repository.py`.
- Observabilidade: `core/observability/{__init__,tracing,metrics,instrumentation,module}.py`,
  `api/observability_middleware.py`.
- API: `api/routes/{plugins,workflows,scheduler,observability}.py`.
- UI: `desktop/ui/src/components/{MarketplaceView,WorkflowBuilderView,SchedulerView,ObservabilityView}.tsx`.
- Testes: `tests/test_p4_platform.py`, `tests/test_p4_scheduler.py`,
  `tests/test_p4_observability.py`, `tests/test_p4_api.py`,
  `desktop/ui/src/api/client.phase4.test.ts`,
  `desktop/ui/src/components/Phase4Views.test.tsx`,
  `desktop/ui/src/App.phase4.test.tsx`.

Arquivos modificados relevantes:

- `core/{__init__,config,events}.py`,
  `core/database/{schema,module,seed}.py`,
  `core/agent/{runtime,executor}.py`, `core/workflow/{__init__,definition,executor,module}.py`.
- `api/{routes/__init__,schemas,server}.py`, `docs/openapi.json`,
  `desktop/ui/src/{App.tsx,types.ts,styles.css}`, `desktop/ui/src/api/{client,types,schema.d.ts}`.
- `desktop/ui/src/components/TopBar.tsx`, `tests/test_p1_security.py`.

Testes executados:

- `.venv/bin/python -m pytest tests/test_p4_platform.py -q` — **48 passed**.
- `.venv/bin/python -m pytest tests/test_p4_scheduler.py -q` — **13 passed**.
- `.venv/bin/python -m pytest tests/test_p4_observability.py -q` — **16 passed**.
- `.venv/bin/python -m pytest tests/test_p4_api.py -q` — **6 passed**.
- `.venv/bin/python scripts/export_openapi.py --check` — contrato em sincronia
  (66 paths, 97 schemas, versão 3.0.0).
- `.venv/bin/python -m pytest -q` — **495 passed**.
- `cd desktop/ui && npm run typecheck && npm run test:run && npm run build && npm run check:api` — ok (7 arquivos, 41 testes; build Vite ok; tipos em sincronia).
- `cd workers/go && go test ./...` — `ok github.com/ryo-ai/ryo/workers/contracts`.
- `.venv/bin/python -m compileall -q core api scripts tests` — ok.

Problemas/pendências conhecidos:

- Observabilidade usa implementação própria compatível com W3C/OTLP JSON
  (sem `opentelemetry.sdk` instalado); exportação OTLP foi validada com
  servidor local de teste, não contra coletor externo real.
- Scheduler e plugins são in-process (threads); não há coordenação distribuída
  entre múltiplas instâncias do backend.
- Execução de código de plugins permanece desabilitada por padrão; o catálogo
  builtin é local e ainda não há repositório remoto/assinatura de terceiros.
- Compilação nativa Tauri/Rust e WebView real foram validadas na Fase 5;
  o instalador empacotado (`.deb`/AppImage/MSI) ainda não foi validado neste
  ambiente (pendência da Fase 5).
- ChromaDB/PostgreSQL/pgvector/`sentence-transformers` continuam ausentes no
  ambiente (pendências da Fase 1 permanecem registradas).

## Fase 5 — Desktop nativo e experiência de uso

| ID | Tarefa | Status | Depende de | Evidência |
|---|---|---|---|---|
| 5.1 | Comandos `ryo`/`ryo-ai` e launcher confiável | DONE | 2.3.1 | `launcher.py`, `ryo`, `ryo-ai`, `ryo-ai.cmd`, `pyproject.toml`; detecta Rust/Tauri (`tauri` ou `cargo tauri`), instala `node_modules` se faltar e aplica sysroot local (`~/.local/share/ryo-tauri/sysroot` ou `RYO_TAURI_SYSROOT`); `tests/test_launchers.py` |
| 5.2 | Remoção do fallback navegador | DONE | 5.1 | `ryo-ai` falha fechado com orientação clara se Rust/Tauri não estiverem disponíveis; não sobe FastAPI/Vite nem abre navegador automaticamente; `tests/test_launchers.py::test_desktop_sem_tauri_falha_fechado_sem_navegador` |
| 5.3 | CORS explícito para WebView Tauri e Vite dev | DONE | 5.1 | `api/server.py`: regex restrita para `tauri://localhost`, `*.tauri.localhost` e `localhost:5173`/`127.0.0.1:5173` somada a `RYO_CORS_ORIGINS`; `tests/test_desktop_api.py::test_cors_aceita_origens_do_tauri_e_vite_dev` |
| 5.4 | UX inspirada no OpenCode | DONE | 2.1 | Sidebar de áreas, paleta `Ctrl/⌘ K`, comandos slash no composer, atalhos de teclado, preferências, busca de comandos e temas claro/escuro; `desktop/ui/src/components/{Sidebar,CommandPalette,SettingsDialog,icons}.tsx`, `navigation.ts`, `slashCommands.ts`, `App.commands.test.tsx` |
| 5.5 | Validação nativa em modo dev | DONE | 5.1, 2.3.1 | `./ryo-ai` compilou `ryo-desktop` e abriu WebView + sidecar em porta dinâmica; `OPTIONS`/`GET /api/v1/auth/me` e catálogo de plugins responderam 200 via CORS |
| 5.6 | Visual de conversa como agente de IA | DONE | 5.1 | `MessageBubble` com avatar e timestamp, `TypingIndicator` com animação de digitação, `ApprovalModal` para aprovação visível de tool-calls; animações `slideIn`/`bounce` e `prefers-reduced-motion`; `desktop/ui/src/components/{MessageBubble,TypingIndicator,ApprovalModal}.tsx` |
| 5.7 | Acessibilidade e micro-interações | DONE | 5.1 | Contraste do placeholder, foco automático na paleta de comandos, `aria-label` em mensagens, suporte a `prefers-reduced-motion`; `styles.css` atualizado com camada `@layer utilities` |
| 5.8 | Distribuição npm (`ryo-ai`) com bootstrap de dependências | DONE | 5.1 | `package.json`, `scripts/postinstall.js`, `.npmignore`; instalador instala Rust/Cargo, Tauri CLI, Python/.venv e sysroot local, avisando sobre dependências de sistema; tarball sanitizado (sem `.env`/SQLite) e `ryo-ai@1.0.1` publicada; versão `1.0.0` despublicada do registry |
| 5.9 | Correção do modo agente com plugins ativos e análise de arquivos locais | DONE | 4.1, 5.1 | `core/agent/orchestrator.py`: registro legado independe de registry vazio (plugins já registrados não bloqueiam `list_files`/`analyze_file`); `core/agent/legacy_adapter.py`: ferramentas existentes não são sobrescritas; `commands/files.py` e `tools.py`: caminhos absolutos/pastas e `preapproved` sem duplo prompt; E2E `/api/v1/agent/stream` via token desktop aprovou `analyze_file` no PDF e retornou análise |
| 5.10 | Publicar `ryo-ai@1.0.2` com modelo atualizado e correções do agente | BLOCKED | 5.8, 5.9 | `package.json` em `1.0.2`, commit `7540175` e tarball validados (330 arquivos, sem `.env`/SQLite); bloqueado por 2FA do npm (`auth-and-writes`): executar `npm publish --otp=XXXXXX` na raiz do repo |
| 5.11 | Upload de arquivos e imagens pelo botão `+` do composer | DONE | 5.1, 5.9 | `POST /api/v1/attachments` multipart com RBAC `chat:send`, allowlist de documentos/imagens, limite de 20 MB (`RYO_ATTACHMENT_MAX_BYTES`), extração real de PDF/DOCX/PPTX/texto e dimensões de imagem via Pillow; `modules/attachments/service.py` + tabela `attachments` isolam por dono e injetam contexto no chat (texto extraído) e no agente (caminho para tools); UI com botão `+`, input `multiple`, chips/prévias `blob:`, remoção, bloqueio em erro e envio via `FormData` em chat/agente; `tests/test_attachments.py`, `desktop/ui/src/attachments.test.ts`, `client.test.ts`, `App.test.tsx` |
| 5.12 | Seletor nativo Tauri e aprovação de ferramentas para análise de anexos | DONE | 5.9, 5.11 | `desktop/src-tauri/src/main.rs`: comando `select_files` usa `tauri-plugin-dialog` (`blocking_pick_files`, múltipla seleção), lê apenas arquivos escolhidos pelo usuário, valida extensão/tamanho (20 MB) e devolve bytes em base64; `desktop/ui/src/desktop/bridge.ts` converte para `File` e envia via `FormData`; progresso, deduplicação e tratamento de erro no `Composer.tsx`/`App.tsx`; aprovação de tools no desktop usa diálogo nativo `confirm_tool` (sem modal HTML), timeout aumentado para 600 s (`api/routes/agent.py`) e mensagem clara quando a aprovação expira (404); `ApprovalModal.tsx` corrigido para "expira e nega"; testes `App.test.tsx`, `bridge.test.ts`, `test_p2_desktop_rust.py`, `test_p3_multiagent.py` |
| 5.13 | Análise direta de anexos no agente sem prompt e leitura de imagens | DONE | 5.11, 5.12 | `ToolContext.approved_paths` + `Executor._is_approved_attachment_path` pré-autorizam somente os caminhos exatos dos anexos validados do próprio usuário para `analyze_file`/`analyze_code` (sem `approval_request`); qualquer outro caminho continua exigindo `confirm_tool`; `api/routes/agent.py` calcula `approved_paths` via `get_attachment_path`; `commands/files.py:ler_imagem` extrai formato/dimensões/modo/EXIF via Pillow, `analisar_arquivos` aceita PNG/JPG/JPEG/WEBP/GIF/BMP e `build_chat_context` injeta esses metadados reais sem inventar conteúdo visual; `tests/test_attachments.py` (16 testes) |
| 5.14 | Provedor, chave de API e modelo nas Preferências do desktop | DONE | 2.3.1, 5.1 | `api/routes/ai_settings.py`: `GET`/`PUT`/`DELETE /api/v1/settings/ai` com RBAC (`chat:read`/`chat:send`), validação de provedor/modelo/`base_url`, máscara da chave (`••••1234`) sem devolução em claro e remoção (`memory.remover_credenciais_ia`); reaproveita `salvar_credenciais_ia` criptografado e precedência em `ProviderRegistry.resolve(username)`; `SettingsDialog.tsx` com seção Provedor de IA (select, modelo, chave com mostrar/ocultar, URL base, salvar/remover) e `ApiClient` correspondente; contrato OpenAPI regenerado; `tests/test_ai_settings.py`, `SettingsDialog.test.tsx`, `client.test.ts` |

### Evidências da Fase 5

Arquivos criados:

- `api/routes/attachments.py`, `modules/attachments/{__init__,service}.py`
- `desktop/ui/src/attachments.ts`, `desktop/ui/src/attachments.test.ts`,
  `tests/test_attachments.py`
- `desktop/ui/src/components/{Sidebar,CommandPalette,SettingsDialog,icons}.tsx`
- `desktop/ui/src/components/{MessageBubble,TypingIndicator,ApprovalModal}.tsx`
- `desktop/ui/src/{navigation,slashCommands}.ts`
- `desktop/ui/src/App.commands.test.tsx`
- `desktop/src-tauri/Cargo.lock` (lockfile do app Tauri)

Arquivos modificados relevantes:

- `launcher.py`, `ryo`, `ryo-ai`, `ryo-ai.cmd`, `tests/test_launchers.py`
- `api/routes/{__init__,chat,agent}.py`, `api/schemas.py`,
  `core/database/schema.py`, `docs/openapi.json`
- `desktop/ui/src/api/{client.ts,client.test.ts,types.ts,schema.d.ts}`,
  `desktop/ui/src/{App.tsx,App.test.tsx,types.ts}`,
  `desktop/ui/src/components/{Composer,MessageBubble,icons}.tsx`
- `desktop/src-tauri/tauri.conf.json`, `desktop/README.md`, `README.md`,
  `tests/test_p2_desktop_rust.py`
- `api/server.py`, `tests/test_desktop_api.py`, `.env.example`
- `package.json`, `scripts/postinstall.js`, `.npmignore`
- `core/agent/{orchestrator,legacy_adapter}.py`, `commands/files.py`, `tools.py`,
  `tests/test_p0_regressions.py`
- `desktop/ui/src/{App.tsx,App.test.tsx,main.tsx,styles.css,types.ts}`,
  `desktop/ui/src/components/{TopBar,Composer,MessageList,MessageBubble,TypingIndicator,ApprovalModal,icons}.tsx`
- `README.md`, `desktop/README.md`

Testes executados:

- `.venv/bin/python -m pytest tests/test_attachments.py -q` — **12 passed**.
- `.venv/bin/python -m pytest -q` — **523 passed**.
- `.venv/bin/python scripts/export_openapi.py --check` — contrato em sincronia
  (67 paths, 99 schemas).
- `.venv/bin/python -m pytest -q tests/test_p3_multiagent.py tests/test_p0_regressions.py tests/test_p1_agent.py tests/test_core_agent.py` — **184 passed**.
- E2E do sidecar com token desktop e DB do app (cópia): `POST /api/v1/chat/stream` retornou tokens/done com `openai/gpt-oss-120b`; `POST /api/v1/agent/stream` aprovou `analyze_file` para o PDF em `~/Music` e concluiu com análise do documento.
- `npm view ryo-ai versions dist-tags --json` — versões `0.0.0-stage`, `1.0.1`; `latest: 1.0.1` (publicação da `1.0.2` pendente de OTP 2FA).
- `cd desktop/ui && npm run typecheck` — ok.
- `cd desktop/ui && npm run test:run` — **9 arquivos, 59 passed**.
- `cd desktop/ui && npm run build` — ok (Vite dist gerado).
- `cd desktop/ui && npm run check:api` — tipos TS em sincronia.
- `cargo check` (via sysroot do launcher) — `ryo-desktop` compila com `select_files`.
- E2E do agente com anexo e aprovação em tempo real (backend isolado com DB do
  app em cópia): `POST /api/v1/agent/stream` emitiu `approval_request` para
  `analyze_file` no PDF anexado, `POST /api/v1/agent/approvals/{id}` com
  `approved: true` retornou 200 e o stream concluiu com
  `"Existem 14 vídeos faltantes no sprint."`.
- `./ryo-ai` (Tauri dev real com sysroot local) — `ryo-desktop`, WebView e
  sidecar Python iniciados; `/api/v1/auth/me`, `/api/v1/plugins/catalog` e
  `/api/v1/plugins/installed` responderam 200.

Problemas/pendências conhecidos:

- `ryo-ai@1.0.2` (modelo `openai/gpt-oss-120b` + correções do agente) está
  preparada no repo/commit `7540175`, mas ainda não publicada no npm: o
  registry exige OTP 2FA (`auth-and-writes`). Publicar com
  `npm publish --otp=XXXXXX` na raiz do repositório.
- Os anexos de imagem são armazenados com validação Pillow e enviados ao
  modelo com metadados/dimensões; como o provedor atual é text-only, não há
  OCR nem análise visual real (o contexto instrui o modelo a não inventar
  descrição visual). Habilitar visão exige provedor multimodal/OCR.
- O upload do composer limita a 6 anexos por mensagem na UI e a 10 no backend;
  anexos enviados mas não usados permanecem em `uploads/attachments` (não há
  rotina de expurgo/limpeza automática).
- Instalador empacotado do desktop (bundle Tauri `.deb`/AppImage/MSI) não foi
  gerado/validado; a validação nativa foi feita em `tauri dev`.
- Este ambiente Linux não tem os pacotes `-dev` do sistema com `sudo`; o
  sysroot local em `~/.local/share/ryo-tauri/sysroot` foi preparado a partir de
  `.deb`s extraídos. O launcher consome esse sysroot (ou `RYO_TAURI_SYSROOT`),
  mas não o cria automaticamente.
- O tema e a sidebar ainda não persistem a preferência de colapso entre
  sessões (apenas o tema é salvo em `localStorage`).

## Registro de execução

| Data | Fase | Testes | Resultado |
|---|---|---|---|
| 2026-12-18 | 0 | `.venv/bin/python -m pytest -q` | 118 passed, 1 deselected |
| 2026-12-18 | 1 | `.venv/bin/python -m pytest tests/test_p1_rag.py -q` | 39 passed |
| 2026-12-18 | 1 | `.venv/bin/python -m pytest tests/test_p1_router.py -q` | 49 passed |
| 2026-12-18 | 1 | `.venv/bin/python -m pytest tests/test_p1_agent.py -q` | 51 passed |
| 2026-12-18 | 1 | `.venv/bin/python -m pytest -q` | 258 passed |
| 2026-12-18 | 2 | `.venv/bin/python -m pytest tests/test_p2_openapi_contract.py tests/test_p2_desktop_rust.py tests/test_p2_workers_contract.py -q` | 58 passed |
| 2026-12-18 | 2 | `cd desktop/ui && npm run typecheck` | ok |
| 2026-12-18 | 2 | `cd desktop/ui && npm run test:run` | 4 arquivos, 28 passed |
| 2026-12-18 | 2 | `cd desktop/ui && npm run build` | build ok (dist gerado) |
| 2026-12-18 | 2 | `cd desktop/ui && npm run check:api` | tipos TS em sincronia |
| 2026-12-18 | 2 | `cd workers/go && go test ./...` | ok |
| 2026-12-18 | 2 | `.venv/bin/python -m pytest -q` | 316 passed |
| 2026-12-19 | 3 | `.venv/bin/python -m pytest tests/test_p3_multiagent.py -q` | 96 passed |
| 2026-12-19 | 3 | `.venv/bin/python -m pytest tests/test_p2_openapi_contract.py -q` | 8 passed |
| 2026-12-19 | 3 | `.venv/bin/python scripts/export_openapi.py --check` | em sincronia (45 paths, 74 schemas) |
| 2026-12-19 | 3 | `cd desktop/ui && npm run typecheck && npm run test:run && npm run build && npm run check:api` | ok (28 testes, build ok, tipos em sincronia) |
| 2026-12-19 | 3 | `cd workers/go && go test ./...` | ok |
| 2026-12-19 | 3 | `.venv/bin/python -m pytest -q` | 412 passed |
| 2026-12-20 | 4 | `.venv/bin/python -m pytest tests/test_p4_platform.py tests/test_p4_scheduler.py tests/test_p4_observability.py tests/test_p4_api.py -q` | 83 passed (48+13+16+6) |
| 2026-12-20 | 4 | `.venv/bin/python scripts/export_openapi.py --check` | em sincronia (66 paths, 97 schemas) |
| 2026-12-20 | 4 | `cd desktop/ui && npm run typecheck && npm run test:run && npm run build && npm run check:api` | ok (7 arquivos, 41 testes, build ok, tipos em sincronia) |
| 2026-12-20 | 4 | `cd workers/go && go test ./...` | ok |
| 2026-12-20 | 4 | `.venv/bin/python -m pytest -q` | 495 passed |
| 2026-12-20 | 5 | `.venv/bin/python -m pytest -q` | 507 passed |
| 2026-12-20 | 5 | `cd desktop/ui && npm run typecheck && npm run test:run && npm run build && npm run check:api` | ok (8 arquivos, 47 testes, build ok, tipos em sincronia) |
| 2026-12-20 | 5 | `./ryo-ai` (Tauri dev real, sysroot local) | `ryo-desktop` + WebView + sidecar; `/api/v1/auth/me` 200 |
| 2026-12-21 | 5 | `.venv/bin/python -m pytest -q` | 511 passed |
| 2026-12-21 | 5 | `cd desktop/ui && npm run typecheck && npm run test:run && npm run build && npm run check:api` | ok (8 arquivos, 47 testes, build ok, tipos em sincronia) |
| 2026-12-21 | 5 | E2E sidecar desktop: `/chat/stream` e `/agent/stream` com aprovação de `analyze_file` | ok (chat `openai/gpt-oss-120b`; PDF analisado) |
| 2026-12-21 | 5 | `.venv/bin/python -m pytest tests/test_attachments.py -q` | 12 passed |
| 2026-12-21 | 5 | `.venv/bin/python -m pytest -q` | 523 passed |
| 2026-12-21 | 5 | `.venv/bin/python scripts/export_openapi.py --check` | em sincronia (67 paths, 99 schemas) |
| 2026-12-21 | 5 | `cd desktop/ui && npm run typecheck && npm run test:run && npm run build && npm run check:api` | ok (9 arquivos, 56 testes, build ok, tipos em sincronia) |
