"""
FastAPI Application — haddi (هادی) API.

Main entry point for the REST API.
Combines all route modules and sets up middleware.
"""

import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .dependencies import init_context, get_context, set_context
from .routes.chat import router as chat_router
from .routes.nodes import router as nodes_router
from .routes.manifest import router as manifest_router
from .routes.events import router as events_router


def create_app(project_dir: str = None, assets_dir: str = None, ctx: 'AppContext' = None) -> FastAPI:
    """
    Create and configure the FastAPI application.
    
    Args:
        project_dir: Path to the project directory
        assets_dir: Path to assets directory
        ctx: Optional pre-built AppContext (for testing)
    
    Returns:
        Configured FastAPI app
    """
    if ctx is None:
        if project_dir is None:
            raise ValueError("Either project_dir or ctx must be provided")
        ctx = init_context(project_dir, assets_dir)
    else:
        set_context(ctx)
    
    # Create app
    app = FastAPI(
        title="haddi (هادی) API",
        description="REST API of haddi, the Visual Content OS (fractal micro-document graph)",
        version="0.4.0",  # P4
        docs_url="/docs",
        redoc_url="/redoc"
    )
    
    # CORS: explicit origins only (HADDI_CORS_ORIGINS, comma-separated).
    # Default is none: the SPA is served same-origin (Vite proxy in dev, reverse proxy in prod).
    origins = [o.strip() for o in os.environ.get("HADDI_CORS_ORIGINS", "").split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    
    # Include routes
    app.include_router(chat_router)
    app.include_router(nodes_router)
    app.include_router(manifest_router)
    app.include_router(events_router)
    
    # Root endpoint
    @app.get("/")
    async def root():
        return {
            "name": "haddi (هادی) API",
            "version": "0.4.0",
            "endpoints": {
                "docs": "/docs",
                "chat": "/api/chat/{node_id}",
                "sessions": "/api/sessions",
                "nodes": "/api/nodes/{node_id}",
                "manifest": "/api/manifest",
                "validate": "/api/validate",
                "types": "/api/types",
                "events": "/api/events",
                "events_stream": "/api/events/stream"
            },
            "llm_provider": ctx.llm_provider.name()
        }
    
    # Health check
    @app.get("/health")
    async def health():
        node_count = ctx.repo.count()
        return {
            "status": "healthy",
            "nodes": node_count,
            "sessions": len(ctx.session_manager.list_sessions())
        }
    
    return app


# For uvicorn: uvicorn core.api.app:app
# Or with custom project dir:
#   app = create_app("/path/to/project")
app = None  # Lazy init via create_app()


def run_server(project_dir: str, host: str = "0.0.0.0", port: int = 8000):
    """Run the API server."""
    import uvicorn
    app = create_app(project_dir)
    uvicorn.run(app, host=host, port=port)
