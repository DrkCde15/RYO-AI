"""Contratos Pydantic da API pública (OpenAPI 3.1).

Centraliza requests/responses tipados para que o schema exportado em
``docs/openapi.json`` e os tipos TypeScript gerados em
``desktop/ui/src/api/schema.d.ts`` sejam a fonte de verdade dos contratos
entre backend, frontend e workers.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel, model_validator

# ---------------------------------------------------------------------------
# Erros e respostas genéricas
# ---------------------------------------------------------------------------


class ErrorResponse(BaseModel):
    detail: str


class ValidationIssue(BaseModel):
    loc: list[str | int] = Field(default_factory=list)
    msg: str = "valor inválido"
    type: str = "validation_error"
    ctx: dict[str, Any] | None = None
    input: Any | None = None


class ValidationErrorResponse(BaseModel):
    detail: list[ValidationIssue]


_ERROR_DESCRIPTIONS: dict[int, str] = {
    400: "Requisição inválida",
    401: "Autenticação necessária ou token inválido",
    403: "Permissão negada",
    404: "Recurso não encontrado",
    409: "Conflito de dados",
    500: "Erro interno do servidor",
    502: "Erro em integração externa",
    503: "Serviço temporariamente indisponível",
}


def error_responses(*codes: int) -> dict[int, dict[str, Any]]:
    """Monta respostas de erro padronizadas para decoradores de rota."""
    responses: dict[int, dict[str, Any]] = {}
    for code in codes:
        if code == 422:
            responses[code] = {
                "model": ValidationErrorResponse,
                "description": "Erro de validação de entrada",
            }
        else:
            responses[code] = {
                "model": ErrorResponse,
                "description": _ERROR_DESCRIPTIONS.get(code, "Erro"),
            }
    return responses


class MessageResponse(BaseModel):
    message: str


class HealthResponse(BaseModel):
    status: str
    service: str


# ---------------------------------------------------------------------------
# Autenticação
# ---------------------------------------------------------------------------


class LoginRequest(BaseModel):
    username: str
    password: str


class RegisterRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    token: str
    session_id: str
    username: str


class RegisterResponse(BaseModel):
    message: str
    username: str


class UserInfo(BaseModel):
    username: str
    active: bool
    roles: list[str]
    permissions: list[str]


class VerifyTokenResponse(BaseModel):
    valid: bool
    username: str


# ---------------------------------------------------------------------------
# Chat e agente (SSE)
# ---------------------------------------------------------------------------


class ChatMessageIn(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str


class ChatRequest(BaseModel):
    messages: list[ChatMessageIn] = Field(min_length=1)
    conversation_id: str | None = None
    temperature: float = Field(default=0.4, ge=0.0, le=2.0)


class StreamErrorEvent(BaseModel):
    detail: str


class ChatStreamStartEvent(BaseModel):
    conversation_id: str
    provider: str
    model: str


class ChatStreamTokenEvent(BaseModel):
    text: str


class ChatStreamDoneEvent(BaseModel):
    content: str
    conversation_id: str


class ChatStreamEvent(
    RootModel[
        ChatStreamStartEvent
        | ChatStreamTokenEvent
        | ChatStreamDoneEvent
        | StreamErrorEvent
    ]
):
    """União dos payloads SSE emitidos por ``POST /chat/stream``.

    O nome do evento SSE (``start``, ``token``, ``done``, ``error``) é enviado
    na linha ``event:``; o payload JSON corresponde a um dos modelos da união.
    """


class AgentRequest(BaseModel):
    objective: str = Field(min_length=1)
    session_id: str | None = None


class ApprovalDecision(BaseModel):
    approved: bool


class ApprovalResponse(BaseModel):
    approval_id: str
    approved: bool


class AgentStreamStartEvent(BaseModel):
    objective: str
    session_id: str | None = None


class AgentApprovalRequestEvent(BaseModel):
    approval_id: str
    tool: str
    args: dict[str, Any]
    timeout_seconds: float


class AgentStreamDoneEvent(BaseModel):
    content: str


class AgentStreamEvent(
    RootModel[
        AgentStreamStartEvent
        | AgentApprovalRequestEvent
        | AgentStreamDoneEvent
        | StreamErrorEvent
    ]
):
    """União dos payloads SSE emitidos por ``POST /agent/stream``.

    Eventos: ``start``, ``approval_request``, ``done`` e ``error``.
    """


class SupervisorRequest(BaseModel):
    objective: str = ""
    checkpoint_id: str | None = Field(default=None, max_length=160)
    session_id: str | None = None
    max_parallel: int = Field(default=4, ge=1, le=8)
    max_subtasks: int = Field(default=8, ge=1, le=12)
    failure_policy: Literal["continue", "fail_fast"] = "continue"
    subtask_timeout_seconds: float | None = Field(default=300.0, gt=0.0, le=3600.0)

    @model_validator(mode="after")
    def _validate_goal(self) -> "SupervisorRequest":
        if not self.objective.strip() and not (
            self.checkpoint_id and self.checkpoint_id.strip()
        ):
            raise ValueError(
                "objective obrigatorio quando checkpoint_id nao e informado"
            )
        if len(self.objective) > 8000:
            raise ValueError("objective excede o limite de 8000 caracteres")
        return self


class SupervisorSubtaskInfo(BaseModel):
    id: str
    title: str = ""
    objective: str = ""
    agent: str = ""
    depends_on: list[str] = Field(default_factory=list)
    status: str = "pending"
    result: str = ""
    error: str = ""
    task_id: str = ""
    run_id: str = ""
    steps: int = 0
    duration_ms: float = 0.0
    started_at: str = ""
    finished_at: str = ""


class SupervisorStreamStartEvent(BaseModel):
    objective: str
    session_id: str | None = None
    checkpoint_id: str | None = None


class SupervisorStreamDoneEvent(BaseModel):
    content: str
    state: str
    task_id: str
    run_id: str
    objective: str = ""
    error: str = ""
    subtasks: list[SupervisorSubtaskInfo] = Field(default_factory=list)
    checkpoints: list[str] = Field(default_factory=list)
    resumed_from: str | None = None
    max_parallel: int = 0


class SupervisorStreamEvent(
    RootModel[
        SupervisorStreamStartEvent
        | AgentApprovalRequestEvent
        | SupervisorStreamDoneEvent
        | StreamErrorEvent
    ]
):
    """União dos payloads SSE emitidos por ``POST /agent/supervisor/stream``.

    Eventos: ``start``, ``approval_request``, ``done`` e ``error``.
    """


SSE_EVENT_MODELS: tuple[type[BaseModel], ...] = (
    ChatStreamStartEvent,
    ChatStreamTokenEvent,
    ChatStreamDoneEvent,
    AgentStreamStartEvent,
    AgentApprovalRequestEvent,
    AgentStreamDoneEvent,
    SupervisorStreamStartEvent,
    SupervisorSubtaskInfo,
    SupervisorStreamDoneEvent,
    StreamErrorEvent,
    ChatStreamEvent,
    AgentStreamEvent,
    SupervisorStreamEvent,
)

# Aliases públicos usados nas anotações ``responses=`` das rotas.
CHAT_SSE_RESPONSE: dict[str, Any] = {
    "description": (
        "Stream SSE com eventos `start`, `token`, `done` e `error`; "
        "payloads descritos em ChatStreamEvent."
    ),
    "content": {
        "text/event-stream": {
            "schema": {"$ref": "#/components/schemas/ChatStreamEvent"}
        }
    },
}
AGENT_SSE_RESPONSE: dict[str, Any] = {
    "description": (
        "Stream SSE com eventos `start`, `approval_request`, `done` e `error`; "
        "payloads descritos em AgentStreamEvent."
    ),
    "content": {
        "text/event-stream": {
            "schema": {"$ref": "#/components/schemas/AgentStreamEvent"}
        }
    },
}
SUPERVISOR_SSE_RESPONSE: dict[str, Any] = {
    "description": (
        "Stream SSE do supervisor multiagente com eventos `start`, "
        "`approval_request`, `done` e `error`; payloads descritos em "
        "SupervisorStreamEvent."
    ),
    "content": {
        "text/event-stream": {
            "schema": {"$ref": "#/components/schemas/SupervisorStreamEvent"}
        }
    },
}


# ---------------------------------------------------------------------------
# Permissões / RBAC
# ---------------------------------------------------------------------------


class RoleCreate(BaseModel):
    name: str
    description: str = ""


class PermissionCreate(BaseModel):
    resource: str
    action: str
    description: str = ""


class RoleAssign(BaseModel):
    username: str
    role_id: str


class PermissionAssign(BaseModel):
    role_id: str
    permission_id: str


class Role(BaseModel):
    id: str
    name: str
    description: str | None = None
    created_at: str | None = None


class RoleCreated(BaseModel):
    id: str
    name: str
    description: str = ""


class Permission(BaseModel):
    id: str
    resource: str
    action: str
    description: str | None = None
    created_at: str | None = None


class PermissionCreated(BaseModel):
    id: str
    resource: str
    action: str
    description: str = ""


class RolePermission(BaseModel):
    id: str
    resource: str
    action: str
    description: str | None = None


class UserRole(BaseModel):
    id: str
    name: str
    description: str | None = None
    granted_at: str | None = None


class UserPermission(BaseModel):
    resource: str
    action: str
    description: str | None = None


class PermissionCheckResponse(BaseModel):
    has_permission: bool


# ---------------------------------------------------------------------------
# RAG
# ---------------------------------------------------------------------------


class SearchRequest(BaseModel):
    query: str
    n_results: int = 5


class SearchResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    content: str = ""
    score: float | None = None
    rrf_score: float | None = None
    vector_score: float | None = None
    bm25_score: float | None = None
    rerank_score: float | None = None
    retrieval_sources: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class RagSearchResponse(BaseModel):
    query: str
    results: list[SearchResult]
    count: int


class RagContextResponse(BaseModel):
    query: str
    context: str


class UploadDocumentResponse(BaseModel):
    message: str
    document_id: str
    filename: str
    file_size: int
    embedding_version: str = ""


class DocumentInfo(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    filename: str | None = None
    original_name: str | None = None
    file_type: str | None = None
    file_size: int | None = None
    username: str | None = None
    department: str | None = None
    uploaded_at: str | None = None
    processed: int | None = None
    content_hash: str | None = None
    embedding_version: str | None = None


class ReindexError(BaseModel):
    document_id: str
    error: str


class ReindexResponse(BaseModel):
    documents: int
    chunks: int
    errors: list[ReindexError]


class RetrievalStats(BaseModel):
    model_config = ConfigDict(extra="allow")

    queries: int = 0
    lexical_queries: int = 0
    vector_queries: int = 0
    hybrid_queries: int = 0
    lexical_only_queries: int = 0
    embedding_unavailable: int = 0
    vector_errors: int = 0
    rerank_calls: int = 0
    rerank_cross_encoder: int = 0
    rerank_lexical: int = 0
    results_returned: int = 0
    avg_results: float = 0.0
    avg_latency_ms: float = 0.0
    modes: dict[str, int] = Field(default_factory=dict)
    ingestions: int = 0
    duplicate_ingestions: int = 0
    embedded_chunks: int = 0
    reindex_runs: int = 0
    reindexed_chunks: int = 0


class RagStatsResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    total_documents: int
    total_chunks: int
    total_vectors: int
    embedding_version: str
    embedding_available: bool
    retrieval: RetrievalStats
    chroma: dict[str, Any]


# ---------------------------------------------------------------------------
# Geração de documentos
# ---------------------------------------------------------------------------


class ContentBlock(BaseModel):
    type: str = "paragraph"
    text: str = ""
    style: str | None = None
    data: list[list[str]] | None = None


class DocxRequest(BaseModel):
    title: str
    content: list[ContentBlock]
    filename: str | None = None
    author: str = "RYO"


class PdfRequest(BaseModel):
    title: str
    content: list[ContentBlock]
    filename: str | None = None
    author: str = "RYO"


class SlideBlock(BaseModel):
    type: str = "content"
    title: str = ""
    items: list[str] | None = None
    content: str | None = None


class PptxRequest(BaseModel):
    title: str
    slides: list[SlideBlock]
    filename: str | None = None
    author: str = "RYO"


class TemplateGenerateRequest(BaseModel):
    template_id: str
    valores: dict[str, Any]
    format: str = "docx"
    filename: str | None = None


class DocumentGeneratedResponse(BaseModel):
    message: str
    path: str


class TemplateInfo(BaseModel):
    id: str
    name: str
    role: str
    description: str | None = None
    placeholders: list[Any] = Field(default_factory=list)


class TemplatesResponse(BaseModel):
    templates: list[TemplateInfo]
    count: int


# ---------------------------------------------------------------------------
# Integrações GitHub / GitLab
# ---------------------------------------------------------------------------


class GitHubConfig(BaseModel):
    token: str


class GitLabConfig(BaseModel):
    token: str
    url: str = "https://gitlab.com"


class GitHubRepo(BaseModel):
    name: str
    full_name: str
    description: str | None = None
    url: str
    language: str | None = None
    stars: int = 0
    forks: int = 0
    private: bool = False


class GitHubRepoDetail(GitHubRepo):
    default_branch: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class GitHubCommit(BaseModel):
    sha: str
    message: str
    author: str
    date: str | None = None
    url: str | None = None


class GitHubPullRequest(BaseModel):
    number: int
    title: str
    state: str
    author: str
    created_at: str | None = None
    url: str | None = None
    body: str = ""


class GitHubDiffResponse(BaseModel):
    summary: str


class GitLabProject(BaseModel):
    id: int
    name: str
    path_with_namespace: str
    description: str | None = None
    url: str | None = None
    default_branch: str | None = None
    visibility: str | None = None
    last_activity: str | None = None


class GitLabProjectDetail(GitLabProject):
    created_at: str | None = None


class GitLabCommit(BaseModel):
    sha: str
    message: str
    author: str
    date: str | None = None
    url: str | None = None


class GitLabMergeRequest(BaseModel):
    iid: int
    title: str
    state: str
    author: str
    created_at: str | None = None
    url: str | None = None
    description: str = ""


class GitLabPipeline(BaseModel):
    id: int
    status: str
    ref: str
    sha: str
    created_at: str | None = None
    url: str | None = None
