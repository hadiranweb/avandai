"""
Dependency Injection for FastAPI.

Creates and shares engine instances across all routes.
"""

import json
import os
from pathlib import Path
from typing import Optional

from ..store.file_repository import FileRepository
from ..store.postgres_repository import PostgresRepository
import os as _os
from ..engine.patch_engine import PatchEngine
from ..engine.commit_pipeline import CommitPipeline
from ..engine.rbac import RBAC
from ..engine.locking import LockingEngine
from ..engine.manifest import build_manifest, rebuild_manifest
from ..engine.impact import ImpactAnalyzer
from ..engine.events import EventBus
from ..chat.agent_router import AgentRouter
from ..chat.context_builder import ContextBuilder
from ..chat.session import SessionManager
from ..chat.chat_engine_v2 import ScopedChatEngineV2
from ..llm.provider import create_provider, LLMProvider


class AppContext:
    """
    Application context holding all engine instances.
    Created once at startup, shared across all routes.
    """
    
    def __init__(self, project_dir: str, assets_dir: str = None,
                 backend: str = None, dsn: str = None):
        """
        Initialize app context.
        
        Args:
            project_dir: Path to the project directory (contains .node.json files)
            assets_dir: Path to assets directory (defaults to graph-core/assets)
            backend: 'postgres' (primary, default) or 'file'. Env AVANDAI_REPO_BACKEND overrides the default.
            dsn: Postgres DSN (env AVANDAI_DATABASE_URL when omitted)
        """
        self.project_dir = Path(project_dir)
        self.assets_dir = Path(assets_dir) if assets_dir else Path(__file__).parent.parent.parent / "assets"
        
        # Load registry and schemas
        self.type_registry = self._load_json(self.assets_dir / "type_registry.json")
        self.envelope_schema = self._load_json(self.assets_dir / "schemas" / "envelope.schema.json")
        self.type_schemas = self._load_type_schemas()
        
        # Core engines
        backend = (backend or _os.environ.get("AVANDAI_REPO_BACKEND", "postgres")).lower()
        if backend == "postgres":
            # project_id = project directory name, so one Postgres database holds many projects
            self.repo = PostgresRepository(dsn=dsn, project_id=self.project_dir.name)
        elif backend == "file":
            self.repo = FileRepository(str(self.project_dir))
        else:
            raise ValueError(f"unknown repository backend: {backend!r}")
        self.backend = backend
        self.patch_engine = PatchEngine(self.type_registry, self.envelope_schema, self.type_schemas)
        self.rbac = RBAC(self.type_registry)
        self.locking = LockingEngine()
        self.events = EventBus()

        # Commit pipeline — the single mutation path (T2)
        self.commit_pipeline = CommitPipeline(
            repo=self.repo,
            patch_engine=self.patch_engine,
            rbac=self.rbac,
            locking=self.locking,
            events=self.events,
            project_id=self.project_dir.name,
        )
        
        # Chat components
        self.agent_router = AgentRouter(str(self.assets_dir / "type_registry.json"))
        self.context_builder = ContextBuilder(self.repo, self.type_registry)
        self.session_manager = SessionManager(
            sessions_dir=str(self.project_dir / "_runs" / "chat")
        )
        
        # LLM Provider
        self.llm_provider = create_provider("auto")
        
        # Chat engine
        self.chat_engine = ScopedChatEngineV2(
            repo=self.repo,
            patch_engine=self.patch_engine,
            rbac=self.rbac,
            locking=self.locking,
            impact_analyzer=ImpactAnalyzer(self.repo.scan_all()),
            event_bus=self.events,
            manifest_builder=build_manifest,
            type_registry=self.type_registry,
            agent_router=self.agent_router,
            context_builder=self.context_builder,
            session_manager=self.session_manager,
            llm_provider=self.llm_provider,
            sessions_dir=str(self.project_dir / "_runs" / "chat"),
            commit_pipeline=self.commit_pipeline,
        )
    
    def _load_json(self, path: Path) -> dict:
        """Load a JSON file."""
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    
    def _load_type_schemas(self) -> dict:
        """Load all per-type schemas."""
        schemas = {}
        schema_dir = self.assets_dir / "schemas"
        if schema_dir.exists():
            for sf in schema_dir.glob("*.schema.json"):
                if sf.name != "envelope.schema.json":
                    schemas[sf.name[: -len(".schema.json")]] = self._load_json(sf)
        return schemas
    
    def rebuild_impact(self):
        """Rebuild impact analyzer with current nodes."""
        self.chat_engine.impact = ImpactAnalyzer(self.repo.scan_all())


# Global context (set at startup)
_ctx: Optional[AppContext] = None


def get_context() -> AppContext:
    """Get the app context."""
    if _ctx is None:
        raise RuntimeError("AppContext not initialized. Call init_context() first.")
    return _ctx


def init_context(project_dir: str, assets_dir: str = None) -> AppContext:
    """Initialize the app context."""
    global _ctx
    _ctx = AppContext(project_dir, assets_dir)
    return _ctx


def set_context(ctx: AppContext):
    """Set the app context (for testing)."""
    global _ctx
    _ctx = ctx
