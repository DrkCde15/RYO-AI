from fastapi import APIRouter

from api.routes.auth import router as auth_router
from api.routes.chat import router as chat_router
from api.routes.agent import router as agent_router
from api.routes.attachments import router as attachments_router
from api.routes.permissions import router as permissions_router
from api.routes.rag import router as rag_router
from api.routes.documents import router as documents_router
from api.routes.github import router as github_router
from api.routes.gitlab import router as gitlab_router
from api.routes.plugins import router as plugins_router
from api.routes.workflows import router as workflows_router
from api.routes.scheduler import router as scheduler_router
from api.routes.observability import router as observability_router
from api.routes.ai_settings import router as ai_settings_router
from api.schemas import MessageResponse

router = APIRouter()

router.include_router(auth_router, prefix="/auth", tags=["Autenticação"])
router.include_router(chat_router, prefix="/chat", tags=["Chat"])
router.include_router(agent_router, prefix="/agent", tags=["Agente Autônomo"])
router.include_router(attachments_router, prefix="/attachments", tags=["Anexos"])
router.include_router(permissions_router, prefix="/permissions", tags=["Permissões"])
router.include_router(rag_router, prefix="/rag", tags=["RAG - Busca Semântica"])
router.include_router(documents_router, prefix="/documents", tags=["Geração de Documentos"])
router.include_router(github_router, prefix="/github", tags=["Integração GitHub"])
router.include_router(gitlab_router, prefix="/gitlab", tags=["Integração GitLab"])
router.include_router(plugins_router, prefix="/plugins", tags=["Plugins e Marketplace"])
router.include_router(workflows_router, prefix="/workflows", tags=["Workflows"])
router.include_router(scheduler_router, prefix="/scheduler", tags=["Scheduler"])
router.include_router(
    observability_router, prefix="/observability", tags=["Observabilidade"]
)
router.include_router(ai_settings_router, prefix="/settings/ai", tags=["Configurações de IA"])


@router.get("/routes", response_model=MessageResponse)
async def list_routes():
    return {"message": "RYO API v3.0 - Rotas disponíveis em /docs"}
