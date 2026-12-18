from fastapi import APIRouter, HTTPException, Depends

from api.middleware import require_permission
from api.schemas import (
    ContentBlock,
    DocxRequest,
    DocumentGeneratedResponse,
    PdfRequest,
    PptxRequest,
    SlideBlock,
    TemplateGenerateRequest,
    TemplatesResponse,
    error_responses,
)
from modules.documents import generate_docx, generate_pdf, generate_pptx
from modules.documents.template_engine import listar_templates, gerar_documento_de_template
from modules.audit.logger import audit_log

router = APIRouter()


@router.post(
    "/docx",
    response_model=DocumentGeneratedResponse,
    responses=error_responses(401, 403, 422, 500),
)
async def create_docx(
    req: DocxRequest,
    username: str = Depends(require_permission("documents", "generate")),
):
    try:
        content_dicts = [b.model_dump() for b in req.content]
        output_path = generate_docx(
            title=req.title,
            content=content_dicts,
            filename=req.filename,
            author=req.author,
        )
        audit_log(
            username=username,
            action="generate_docx",
            resource="documents",
            details=f"Título: {req.title}",
            status="success",
        )
        return {"message": "Documento gerado", "path": output_path}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao gerar DOCX: {str(e)}")


@router.post(
    "/pdf",
    response_model=DocumentGeneratedResponse,
    responses=error_responses(401, 403, 422, 500),
)
async def create_pdf(
    req: PdfRequest,
    username: str = Depends(require_permission("documents", "generate")),
):
    try:
        content_dicts = [b.model_dump() for b in req.content]
        output_path = generate_pdf(
            title=req.title,
            content=content_dicts,
            filename=req.filename,
            author=req.author,
        )
        audit_log(
            username=username,
            action="generate_pdf",
            resource="documents",
            details=f"Título: {req.title}",
            status="success",
        )
        return {"message": "Documento gerado", "path": output_path}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao gerar PDF: {str(e)}")


@router.post(
    "/pptx",
    response_model=DocumentGeneratedResponse,
    responses=error_responses(401, 403, 422, 500),
)
async def create_pptx(
    req: PptxRequest,
    username: str = Depends(require_permission("documents", "generate")),
):
    try:
        slides_dicts = [s.model_dump() for s in req.slides]
        output_path = generate_pptx(
            title=req.title,
            slides=slides_dicts,
            filename=req.filename,
            author=req.author,
        )
        audit_log(
            username=username,
            action="generate_pptx",
            resource="documents",
            details=f"Título: {req.title}",
            status="success",
        )
        return {"message": "Documento gerado", "path": output_path}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao gerar PPTX: {str(e)}")


@router.get(
    "/templates",
    response_model=TemplatesResponse,
    responses=error_responses(401, 403),
)
async def list_templates_endpoint(
    username: str = Depends(require_permission("documents", "generate")),
):
    templates = listar_templates(username)
    return {"templates": templates, "count": len(templates)}


@router.post(
    "/templates/generate",
    response_model=DocumentGeneratedResponse,
    responses=error_responses(401, 403, 404, 422, 500),
)
async def generate_from_template(
    req: TemplateGenerateRequest,
    username: str = Depends(require_permission("documents", "generate")),
):
    try:
        output_path = gerar_documento_de_template(
            template_id=req.template_id,
            valores=req.valores,
            username=username,
            formato=req.format,
            filename=req.filename,
        )
        audit_log(
            username=username,
            action="generate_from_template",
            resource="documents",
            details=f"Template: {req.template_id}",
            status="success",
        )
        return {"message": "Documento gerado a partir de template", "path": output_path}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao gerar documento: {str(e)}")
