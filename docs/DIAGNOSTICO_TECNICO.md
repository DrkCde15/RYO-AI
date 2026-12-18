# Diagnóstico Técnico — RYO AI

Data: 2026-12-18
Escopo: revisão do código real do repositório (não apenas da documentação), com foco
na consolidação do core, segurança de ferramentas, RAG, roteamento de modelos e
pontos de entrada.

## 1. Metodologia

1. Leitura de `README.md`, `pyproject.toml`, `requirements.txt`, `core/`, `api/`,
   `modules/`, `models/`, `desktop/` e `tests/`.
2. Execução da suíte existente com o ambiente virtual do projeto
   (`.venv/bin/python -m pytest`).
3. Inspeção dos fluxos reais de execução: CLI (`main.py` → `commands/` → `agent.py`),
   API (`api/routes/agent.py`), desktop (`desktop/ui/app.js` → API), MCP
   (`mcps/server.py`) e workflows (`core/workflow/executor.py`).
4. Verificação de dependências instaladas no ambiente (ChromaDB e
   sentence-transformers não estão instalados; `jsonschema`, `numpy`, FastAPI e
   Pydantic estão).

## 2. Inventário resumido

| Camada | Estado real |
|---|---|
| Núcleo | `core/` com container, event bus, módulos, repositórios e ciclo de vida |
| Agente moderno | `core/agent/` com planner, executor, registry, orchestrator e adapter legado |
| Agente legado | `agent.py` (planejamento próprio + `tools.execute_tool`) e shim que tenta o orchestrator |
| Ferramentas | `tools.py` (TOOLS legadas) + `BaseTool` do core |
| RAG | `modules/rag/` (API/Streamlit) e `core/knowledge/` (serviço do core) |
| Modelos | `core/ai/` (gateway/provedor OpenAI-compatível) e `models/` (roteador local/HF) |
| API | FastAPI em `api/`, com JWT/RBAC e token efêmero do desktop |
| Desktop | Tauri v2 + UI estática + sidecar Python; build Rust não verificado no ambiente |
| Workflows | `core/workflow/` com executor concorrente e scheduler em memória |
| Testes | 118 passando; 1 falha preexistente dependente de `.env` local |

## 3. Achados críticos

### C1 — Dois runtimes de agente e fallback silencioso

`agent.py` contém uma implementação completa de planejamento/execução e um shim
`_try_orchestrator()` que:

- captura **qualquer** exceção do orchestrator;
- cai silenciosamente para o runtime legado;
- não registra a causa raiz.

Isso viola o requisito de runtime único e mascara falhas de configuração,
permissões e ferramentas. O CLI usa esse caminho via
`commands.executar_agente_comando`.

**Risco:** alto (comportamento divergente, auditoria inconsistente, difícil de testar).

### C2 — Confirmação padrão do Executor autoriza tudo

`core/agent/executor.py` define:

```python
@staticmethod
def _default_confirm(tool_name, args) -> bool:
    return True
```

Quando o `Agent` é criado sem `confirm_callback` (workflow `AGENT`, chamadas
diretas, integrações futuras), qualquer ferramenta marcada com
`requires_confirmation=True` é executada sem aprovação.

**Risco:** crítico (bypass de aprovação).

### C3 — Adapter legado desliga a confirmação do core

`core/agent/legacy_adapter.py` registra todas as ferramentas com
`requires_confirmation=False` e delega a confirmação ao `tools.execute_tool`,
que usa `ryo_ask()` (prompt de terminal). Consequências:

- o diálogo nativo do desktop nunca é acionado para ferramentas legadas;
- em API/MCP não há terminal, então a confirmação pode bloquear ou falhar;
- a política de risco do core não enxerga as ferramentas sensíveis.

**Risco:** crítico (aprovação inconsistente e dependente de I/O de terminal).

### C4 — Falta de validação, autorização e auditoria por ferramenta

O `ToolRegistry` executa qualquer ferramenta com qualquer dicionário de
argumentos. Não há:

- validação de schema/Pydantic;
- verificação de permissão por ferramenta;
- classificação de risco;
- timeout;
- histórico persistente de execuções;
- proteção contra execução duplicada;
- estados formais de aprovação.

**Risco:** alto (entradas inválidas, execução indevida, ausência de trilha).

### C5 — RAG com embeddings artificiais e fallback silencioso

Há dois geradores de embeddings por hash MD5:

- `core/knowledge/embedder.py` → `_HashEmbedder`;
- `modules/rag/engine.py` → `SimpleEmbeddingFunction`.

Esses vetores não representam similaridade semântica. O fallback é acionado
quando `sentence-transformers`/Chroma não estão disponíveis, sem erro explícito.
Além disso:

- `modules/rag/engine.py` usa o embedding default do Chroma, que pode não ser o
  mesmo modelo usado na indexação;
- não há versão de embedding registrada;
- não há busca lexical BM25, fusão híbrida, reranker real nem avaliação;
- `SemanticSearch` compartilha documentos por departamento, enquanto o acesso
  direto (`pode_acessar_documento`) só permite dono ou admin — política
  inconsistente e potencial vazamento entre usuários do mesmo departamento.

**Risco:** alto (resultados enganosos, vazamento de documentos, impossibilidade
de reindexar com segurança).

### C6 — Roteador de modelos incompleto

`models/router.py` apenas mapeia tipo de tarefa → nome de modelo local. Não há:

- seleção por capacidade/disponibilidade;
- fallback entre provedores;
- health check;
- retry com backoff + jitter (o provedor OpenAI tem retry básico, sem jitter);
- circuit breaker;
- timeout/concorrência configuráveis;
- métricas de latência/tokens/custo;
- cache.

`core/ai/registry.py` ignora o parâmetro `task` em `resolve()`, e
`BaseProvider.get_response()` converte **qualquer** exceção em
`"AI provider error."`, tratando erro de provedor como resposta válida.

**Risco:** alto (indisponibilidade silenciosa, respostas falsas, sem observabilidade).

### C7 — Workflows contornam a execução segura

`WorkflowExecutor._execute_tool_step()` chama `ToolRegistry.execute()`
diretamente, sem validação, permissão, timeout ou aprovação. O step `AGENT`
cria `Agent(...)` sem `confirm_callback`, caindo no default que autoriza tudo
(C2).

**Risco:** crítico (workflow é um caminho de bypass).

### C8 — Contratos e observabilidade ainda parciais

- Muitas rotas não declaram `response_model`/schemas de erro padronizados.
- Não há WebSocket de eventos.
- Não há tipos TypeScript gerados a partir do OpenAPI.
- Métricas de execução, tokens e custos não são centralizadas.
- `agent_steps` existe no schema, mas o runtime moderno não persiste cada passo
  de forma estruturada (apenas a tarefa final).
- `tool_executions` (histórico/auditoria por ferramenta) não existe.

**Risco:** médio/alto (dificulta Fase 4 e depuração).

### C9 — Desktop e empacotamento

- O lado Rust foi escrito, mas `cargo`/WebKitGTK não estão disponíveis neste
  ambiente; a compilação não foi verificada.
- O sidecar ainda depende do `.venv` local; PyInstaller/`externalBin` está
  documentado, mas não implementado.
- O token efêmero é passado por variável de ambiente ao processo filho (ok para
  o escopo local), mas ainda não há keychain para chaves de provedores.

**Risco:** médio (bloqueio de release, não de arquitetura).

## 4. Achados médios

- `core/ai/openai_compatible.py` faz retry com `sleep(2**attempt)` sem jitter e
  sem circuit breaker; 429 usa `Retry-After` sem limite superior.
- `ProviderRegistry.create_from_env()` só considera `self._settings.ai_provider`;
  `fallback_provider` existe em `Settings`, mas não é usado.
- `core/knowledge/rag.py` faz "rerank" por contagem de palavras, não semântico.
- `modules/rag/search.py` faz fallback lexical por `str.count`, sem BM25.
- `DocumentProcessor.chunk_text` colapsa quebras de linha antes de dividir,
  prejudicando parágrafos.
- `core/database/schema.py` e `database/sqlite/schema.py` duplicam definições;
  o seeder canônico é `core/database/seed.py`.
- `WorkflowScheduler` é em memória (perde agendamentos ao reiniciar) — Fase 4.
- Não há sandbox de código no fluxo do agente; `modules/sandbox` existe, mas não
  é usado pelo runtime.

## 5. Baseline de testes

Comando:

```bash
.venv/bin/python -m pytest -q
```

Resultado antes das mudanças desta evolução:

- 118 passed, 1 deselected.
- A falha/deseleção preexistente é `tests/test_api_integration.py::test_rota_protegida_sem_token`,
  causada por `API_TOKEN` presente no `.env` local (a API aceita o token global).

## 6. Prioridades de correção (Fase 1)

1. Runtime único: orchestrator oficial; legado apenas como adapter documentado.
2. Negar por padrão toda operação que exija aprovação sem callback explícito.
3. Levar aprovação/risco/permissão para o adapter legado e para workflows.
4. Validação de argumentos + timeout + histórico + idempotência.
5. Remover embeddings por hash; exigir provedor real ou falhar com erro claro.
6. Implementar busca lexical BM25, fusão híbrida, reranker e avaliação.
7. Implementar roteador com fallback, circuit breaker, retry com jitter e métricas.
8. Cobrir tudo com testes e atualizar a documentação.

## 7. Fora do escopo imediato (fases seguintes)

- Frontend React/TypeScript completo, WebSocket e geração de tipos (Fase 2).
- Supervisor multiagente, subagentes e checkpoints (Fase 3).
- Plugin SDK, marketplace, workflow builder visual, OpenTelemetry e scheduler
  persistente (Fase 4).
- Empacotamento do sidecar e assinatura do app desktop.
