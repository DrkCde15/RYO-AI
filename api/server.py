import os
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from database.sqlite.schema import garantir_banco
from database.sqlite.migrations import run_migrations
from api.openapi import install_openapi
from api.observability_middleware import ObservabilityMiddleware
from api.routes import router
from api.schemas import HealthResponse


@asynccontextmanager
async def lifespan(app: FastAPI):
    from core import init_core, Event
    container = init_core()
    container.event_bus.publish(Event("app.startup", {"entry": "api"}))

    garantir_banco()
    run_migrations()

    from api.desktop_auth import ensure_desktop_user

    ensure_desktop_user()
    try:
        yield
    finally:
        container.event_bus.publish(Event("app.shutdown", {"entry": "api"}))
        container.stop_modules()


app = FastAPI(
    title="RYO Enterprise API",
    description="API corporativa do assistente RYO com RAG, RBAC, integrações e geração de documentos",
    version="3.0.0",
    lifespan=lifespan,
)

# CORS explicito: "*" com allow_credentials=True e invalido em navegadores
# e libera o painel para qualquer origem. Configurar via RYO_CORS_ORIGINS.
_origins = [
    origin.strip()
    for origin in os.getenv(
        "RYO_CORS_ORIGINS",
        "http://localhost:8000,http://127.0.0.1:8000,"
        "http://localhost:8501,http://127.0.0.1:8501,"
        "http://localhost:5173,http://127.0.0.1:5173,"
        "tauri://localhost,http://tauri.localhost,https://tauri.localhost",
    ).split(",")
    if origin.strip()
]

# Origens do shell Tauri (WebView nativa) e do Vite dev (beforeDevCommand do
# `tauri dev`). Ficam fora de RYO_CORS_ORIGINS porque o .env costuma trazer
# apenas as origens do painel web e sobrescreveria a lista; a regex e restrita
# a esses hosts/portas e continua exigindo token/JWT nas rotas protegidas.
_TAURI_ORIGIN_REGEX = (
    r"^(?:tauri://localhost|https?://tauri\.localhost|"
    r"https?://(?:localhost|127\.0\.0\.1):5173)$"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_origin_regex=_TAURI_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "traceparent"],
)
app.add_middleware(ObservabilityMiddleware)

install_openapi(app)
app.include_router(router, prefix="/api/v1")

_STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/app", StaticFiles(directory=_STATIC_DIR, html=True), name="static")


@app.get("/", include_in_schema=False)
async def root_redirect():
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/app")


@app.get("/health", response_model=HealthResponse)
async def health_check():
    return {"status": "ok", "service": "RYO Enterprise API"}


def start_server(host: str | None = None, port: int | None = None, reload: bool = False):
    host = host or os.getenv("RYO_API_HOST", "0.0.0.0")
    port = port or int(os.getenv("RYO_API_PORT", "8000"))
    uvicorn.run(
        "api.server:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
    )


if __name__ == "__main__":
    start_server()
