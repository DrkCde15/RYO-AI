import os
import uuid
from pathlib import Path
from fastapi import APIRouter, HTTPException, UploadFile, File, Depends

from api.middleware import get_current_user, require_permission
from api.schemas import (
    DocumentInfo,
    MessageResponse,
    RagContextResponse,
    RagSearchResponse,
    RagStatsResponse,
    ReindexResponse,
    SearchRequest,
    UploadDocumentResponse,
    error_responses,
)
from modules.rag.processor import DocumentProcessor, pode_acessar_documento
from modules.rag.search import SemanticSearch
from modules.audit.logger import audit_log

router = APIRouter()
processor = DocumentProcessor()
searcher = SemanticSearch()

UPLOAD_DIR = Path(__file__).resolve().parent.parent.parent / "uploads"


@router.post(
    "/upload",
    response_model=UploadDocumentResponse,
    responses=error_responses(400, 401, 403, 422, 500),
)
async def upload_document(
    file: UploadFile = File(...),
    username: str = Depends(require_permission("documents", "upload")),
):
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

    file_ext = Path(file.filename).suffix.lower()
    supported = {".pdf", ".docx", ".pptx", ".txt", ".md"}
    if file_ext not in supported:
        raise HTTPException(
            status_code=400,
            detail=f"Formato não suportado: {file_ext}. Use: {', '.join(supported)}",
        )

    file_id = str(uuid.uuid4())
    safe_name = f"{file_id}{file_ext}"
    file_path = UPLOAD_DIR / safe_name

    content = await file.read()
    with open(file_path, "wb") as f:
        f.write(content)

    try:
        doc_id = processor.process_and_store(
            file_path=str(file_path),
            username=username,
            filename=safe_name,
            original_name=file.filename,
            file_type=file_ext,
            file_size=len(content),
        )

        audit_log(
            username=username,
            action="document_upload",
            resource="rag",
            resource_id=doc_id,
            details=f"Arquivo: {file.filename} ({len(content)} bytes)",
            status="success",
        )

        processed_doc = processor.get_document(doc_id) or {}
        return {
            "message": "Documento processado e indexado",
            "document_id": doc_id,
            "filename": file.filename,
            "file_size": len(content),
            "embedding_version": processed_doc.get("embedding_version", ""),
        }
    except Exception as e:
        if file_path.exists():
            file_path.unlink()
        raise HTTPException(status_code=500, detail=f"Erro ao processar documento: {str(e)}")


@router.post(
    "/search",
    response_model=RagSearchResponse,
    response_model_exclude_unset=True,
    responses=error_responses(401, 403, 422),
)
async def search_documents(
    req: SearchRequest,
    username: str = Depends(require_permission("rag", "search")),
):
    results = searcher.search(req.query, n_results=req.n_results, username=username)
    audit_log(
        username=username,
        action="semantic_search",
        resource="rag",
        details=f"Query: {req.query[:100]}",
        status="success",
    )
    return {"query": req.query, "results": results, "count": len(results)}


@router.post(
    "/search/context",
    response_model=RagContextResponse,
    responses=error_responses(401, 403, 422),
)
async def search_with_context(
    req: SearchRequest,
    username: str = Depends(require_permission("rag", "search")),
):
    context = searcher.search_with_context(req.query, n_results=req.n_results, username=username)
    return {"query": req.query, "context": context}


@router.get(
    "/documents",
    response_model=list[DocumentInfo],
    response_model_exclude_unset=True,
    responses=error_responses(401),
)
async def list_documents(
    username: str = Depends(get_current_user),
):
    from modules.permissions.rbac import is_admin

    if is_admin(username):
        return processor.list_documents()
    # Política consistente: apenas o próprio usuário (sem vazamento por
    # departamento para quem não é admin).
    return processor.list_documents(username=username)


@router.get(
    "/documents/{doc_id}",
    response_model=DocumentInfo,
    response_model_exclude_unset=True,
    responses=error_responses(401, 403, 404),
)
async def get_document(
    doc_id: str,
    username: str = Depends(get_current_user),
):
    doc = processor.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Documento não encontrado")
    if not pode_acessar_documento(username, doc):
        raise HTTPException(status_code=403, detail="Acesso negado a este documento")
    return doc


@router.delete(
    "/documents/{doc_id}",
    response_model=MessageResponse,
    responses=error_responses(401, 403, 404),
)
async def delete_document(
    doc_id: str,
    username: str = Depends(require_permission("documents", "delete")),
):
    doc = processor.get_document(doc_id)
    if not pode_acessar_documento(username, doc):
        raise HTTPException(status_code=404, detail="Documento não encontrado")
    processor.delete_document(doc_id)
    audit_log(username, "document_delete", resource="rag", resource_id=doc_id, status="success")
    return {"message": "Documento deletado"}


@router.post(
    "/reindex",
    response_model=ReindexResponse,
    responses=error_responses(401, 403),
)
async def reindex_documents(
    username: str = Depends(require_permission("rag", "index")),
):
    from modules.permissions.rbac import is_admin

    if is_admin(username):
        result = processor.reindex_all()
    else:
        result = processor.reindex_all(username=username)
    audit_log(
        username=username,
        action="rag_reindex",
        resource="rag",
        details=f"docs={result['documents']} chunks={result['chunks']} erros={len(result['errors'])}",
        status="success",
    )
    return result


@router.get(
    "/stats",
    response_model=RagStatsResponse,
    response_model_exclude_unset=True,
    responses=error_responses(401, 403),
)
async def rag_stats(
    username: str = Depends(require_permission("rag", "search")),
):
    stats = processor.stats()
    stats["retrieval"] = searcher.stats()
    try:
        from modules.rag.engine import RAGEngine

        engine_stats = RAGEngine().get_collection_stats()
        stats["chroma"] = engine_stats
    except Exception as exc:
        stats["chroma"] = {"available": False, "error": str(exc)}
    return stats
