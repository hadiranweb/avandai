"""
test_p4_api.py — Unit tests for P4 API Layer.

Tests:
- FastAPI app creation
- Chat endpoints
- Node endpoints
- Manifest endpoints
- Event endpoints
- Error handling
"""

import json
import sys
import tempfile
import shutil
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).parent.parent))

from fastapi.testclient import TestClient

from core.store.file_repository import FileRepository
from core.engine.patch_engine import PatchEngine
from core.engine.rbac import RBAC
from core.engine.locking import LockingEngine
from core.engine.manifest import build_manifest
from core.engine.impact import ImpactAnalyzer
from core.engine.events import EventBus
from core.chat.agent_router import AgentRouter
from core.chat.context_builder import ContextBuilder
from core.chat.session import SessionManager
from core.chat.chat_engine_v2 import ScopedChatEngineV2
from core.llm.provider import MockProvider, LLMResponse, ToolCall
from core.api.dependencies import AppContext, set_context
from core.api.app import create_app


REGISTRY_PATH = "assets/type_registry.json"
ENVELOPE_PATH = "assets/schemas/envelope.schema.json"

with open(REGISTRY_PATH) as f:
    REGISTRY = json.load(f)
with open(ENVELOPE_PATH) as f:
    ENVELOPE = json.load(f)

TYPE_SCHEMAS = {}
schema_dir = Path("assets/schemas")
for sf in schema_dir.glob("*.schema.json"):
    if sf.name != "envelope.schema.json":
        with open(sf) as f:
            TYPE_SCHEMAS[sf.name[: -len(".schema.json")]] = json.load(f)


def make_node(id="TEST_01", type="character", data=None, status="draft", rev=0,
              parent=None, children=None, links=None, title=None):
    now = datetime.now(timezone.utc).isoformat()
    return {
        "id": id, "type": type, "schema": f"{type}@1.0", "rev": rev,
        "title": title or f"Test {id}", "summary": f"Test node {id}",
        "parent": parent, "children": children or [], "links": links or [],
        "data": data or {}, "provenance": {},
        "state": {"status": status, "locked": False, "stale": False, "stale_reason": None},
        "meta": {"created_at": now, "updated_at": now, "updated_by": "test"}
    }


def setup_test_project():
    """Create a test project with sample nodes."""
    tmpdir = tempfile.mkdtemp()
    repo = FileRepository(tmpdir)
    
    # Create nodes
    repo.save(make_node("PRJ", "project", children=["CAT_CHARS", "CAT_SHOTS"]))
    repo.save(make_node("CAT_CHARS", "category", parent="PRJ", children=["CHR_01"]))
    repo.save(make_node("CAT_SHOTS", "category", parent="PRJ", children=["SC01"]))
    repo.save(make_node("CHR_01", "character", parent="CAT_CHARS",
                        data={"role": "protagonist", "demographics": "male 30s", "face_dna": "tired face"},
                        links=[{"rel": "owns", "to": "PRP_01"}],
                        title="Main Character"))
    repo.save(make_node("PRP_01", "prop", parent="CAT_CHARS",
                        data={"name": "Cigarette"},
                        links=[{"rel": "owned_by", "to": "CHR_01"}],
                        title="Cigarette"))
    repo.save(make_node("SC01", "scene", parent="CAT_SHOTS",
                        data={"number": 1, "summary": "Opening scene"},
                        links=[{"rel": "features", "to": "CHR_01"}],
                        title="Opening Scene"))
    
    # Create mock LLM
    mock_llm = MockProvider(responses=[
        LLMResponse(
            text="Let me analyze this character.",
            tool_calls=[ToolCall(id="mock_1", name="read_node", arguments={"node_id": "CHR_01"})],
            stop_reason="tool_use"
        ),
        LLMResponse(
            text="The character looks good. I recommend adding more backstory.",
            tool_calls=[],
            stop_reason="end_turn"
        )
    ])
    
    return tmpdir, repo, mock_llm


# ============================================================
# Test 1: App Creation
# ============================================================
def test_app_creation():
    tmpdir, repo, mock_llm = setup_test_project()
    try:
        ctx = AppContext(
            project_dir=tmpdir,
            assets_dir=str(Path("assets")),
            backend="file"
        )
        ctx.llm_provider = mock_llm
        ctx.chat_engine.llm = mock_llm
        set_context(ctx)
        
        app = create_app(ctx=ctx)
        app.state.ctx = ctx
        
        client = TestClient(app)
        
        # Root endpoint
        response = client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Production Graph API"
        assert "P4" in data["phases"].values() or "✅" in str(data["phases"])
        
        # Health check
        response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert data["nodes"] == 6
        
        print("  ✅ test_app_creation")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 2: Node Endpoints
# ============================================================
def test_node_endpoints():
    tmpdir, repo, mock_llm = setup_test_project()
    try:
        ctx = AppContext(project_dir=tmpdir, assets_dir=str(Path("assets")), backend="file")
        ctx.llm_provider = mock_llm
        ctx.chat_engine.llm = mock_llm
        set_context(ctx)
        
        app = create_app(ctx=ctx)
        client = TestClient(app)
        
        # Read node
        response = client.get("/api/nodes/CHR_01")
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == "CHR_01"
        assert data["type"] == "character"
        assert data["data"]["role"] == "protagonist"
        
        # Read non-existent node
        response = client.get("/api/nodes/NONEXISTENT")
        assert response.status_code == 404
        
        # List children
        response = client.get("/api/nodes/PRJ/children")
        assert response.status_code == 200
        data = response.json()
        assert len(data["nodes"]) == 2
        
        # Get context
        response = client.get("/api/nodes/CHR_01/context")
        assert response.status_code == 200
        data = response.json()
        assert data["target"]["id"] == "CHR_01"
        assert data["parent"]["id"] == "CAT_CHARS"
        
        print("  ✅ test_node_endpoints")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 3: Chat Endpoints
# ============================================================
def test_chat_endpoints():
    tmpdir, repo, mock_llm = setup_test_project()
    try:
        ctx = AppContext(project_dir=tmpdir, assets_dir=str(Path("assets")), backend="file")
        ctx.llm_provider = mock_llm
        ctx.chat_engine.llm = mock_llm
        set_context(ctx)
        
        app = create_app(ctx=ctx)
        client = TestClient(app)
        
        # Start chat
        response = client.post("/api/chat/CHR_01", json={
            "message": "How can I improve this character?"
        })
        assert response.status_code == 200
        data = response.json()
        assert data["agent_type"] == "character_designer"
        assert data["session_id"] is not None
        assert "backstory" in data["response"]
        assert len(data["tool_calls"]) >= 1
        
        session_id = data["session_id"]
        
        # List sessions
        response = client.get("/api/sessions")
        assert response.status_code == 200
        data = response.json()
        assert len(data["sessions"]) >= 1
        
        # Get session
        response = client.get(f"/api/sessions/{session_id}")
        assert response.status_code == 200
        data = response.json()
        assert data["session_id"] == session_id
        
        # Delete session
        response = client.delete(f"/api/sessions/{session_id}")
        assert response.status_code == 200
        
        print("  ✅ test_chat_endpoints")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 4: Manifest Endpoints
# ============================================================
def test_manifest_endpoints():
    tmpdir, repo, mock_llm = setup_test_project()
    try:
        ctx = AppContext(project_dir=tmpdir, assets_dir=str(Path("assets")), backend="file")
        ctx.llm_provider = mock_llm
        ctx.chat_engine.llm = mock_llm
        set_context(ctx)
        
        app = create_app(ctx=ctx)
        client = TestClient(app)
        
        # Get manifest
        response = client.get("/api/manifest")
        assert response.status_code == 200
        data = response.json()
        assert data["total_nodes"] == 6
        assert data["total_edges"] >= 5
        
        # Validate graph
        response = client.post("/api/validate")
        assert response.status_code == 200
        data = response.json()
        assert data["valid"] is True
        assert data["node_count"] == 6
        assert len(data["errors"]) == 0
        
        # Get types
        response = client.get("/api/types")
        assert response.status_code == 200
        data = response.json()
        assert len(data["types"]) > 0
        type_names = [t["name"] for t in data["types"]]
        assert "character" in type_names
        assert "shot" in type_names
        
        print("  ✅ test_manifest_endpoints")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 5: Event Endpoints
# ============================================================
def test_event_endpoints():
    tmpdir, repo, mock_llm = setup_test_project()
    try:
        ctx = AppContext(project_dir=tmpdir, assets_dir=str(Path("assets")), backend="file")
        ctx.llm_provider = mock_llm
        ctx.chat_engine.llm = mock_llm
        set_context(ctx)
        
        app = create_app(ctx=ctx)
        client = TestClient(app)
        
        # Emit some events
        ctx.events.emit("node.updated", {"id": "CHR_01"}, node_id="CHR_01")
        ctx.events.emit("node.patched", {"id": "CHR_01"}, node_id="CHR_01")
        
        # Get events
        response = client.get("/api/events")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 2
        
        # Filter by type
        response = client.get("/api/events?event_type=node.patched")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["type"] == "node.patched"
        
        # Filter by node
        response = client.get("/api/events?node_id=CHR_01")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 2
        
        print("  ✅ test_event_endpoints")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 6: Patch & Status Endpoints
# ============================================================
def test_patch_status_endpoints():
    tmpdir, repo, mock_llm = setup_test_project()
    try:
        ctx = AppContext(project_dir=tmpdir, assets_dir=str(Path("assets")), backend="file")
        ctx.llm_provider = mock_llm
        ctx.chat_engine.llm = mock_llm
        set_context(ctx)
        
        app = create_app(ctx=ctx)
        client = TestClient(app)
        
        # Apply patch
        response = client.post("/api/nodes/CHR_01/patch", json={
            "patch": [{"op": "replace", "path": "/data/role", "value": "antagonist"}],
            "agent_type": "character_designer",
            "reasoning": "Morally gray character"
        })
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "applied"
        assert data["new_rev"] == 1
        
        # Verify change
        response = client.get("/api/nodes/CHR_01")
        assert response.json()["data"]["role"] == "antagonist"
        
        # Change status
        response = client.post("/api/nodes/CHR_01/status", json={
            "status": "in_review",
            "agent_type": "character_designer"
        })
        assert response.status_code == 200
        data = response.json()
        assert data["to"] == "in_review"
        
        print("  ✅ test_patch_status_endpoints")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 7: Commit & Discard
# ============================================================
def test_commit_discard():
    tmpdir, repo, mock_llm = setup_test_project()
    try:
        ctx = AppContext(project_dir=tmpdir, assets_dir=str(Path("assets")), backend="file")
        ctx.llm_provider = mock_llm
        ctx.chat_engine.llm = mock_llm
        set_context(ctx)
        
        app = create_app(ctx=ctx)
        client = TestClient(app)
        
        # Add pending patch to session
        session = ctx.session_manager.create_session("CHR_01", "character_designer")
        ctx.session_manager.add_pending_patch(
            session.session_id,
            node_id="CHR_01",
            patch=[{"op": "replace", "path": "/data/role", "value": "antagonist"}],
            reasoning="Plot twist",
            agent_type="character_designer"
        )
        
        # Commit
        response = client.post(f"/api/sessions/{session.session_id}/commit")
        assert response.status_code == 200
        data = response.json()
        assert len(data["results"]) == 1
        assert data["results"][0]["status"] == "committed"
        
        # Verify change
        node = repo.load("CHR_01")
        assert node["data"]["role"] == "antagonist"
        
        # Add another pending patch
        ctx.session_manager.add_pending_patch(
            session.session_id,
            node_id="CHR_01",
            patch=[{"op": "replace", "path": "/data/role", "value": "protagonist"}],
            reasoning="Never mind",
            agent_type="character_designer"
        )
        
        # Discard
        response = client.post(f"/api/sessions/{session.session_id}/discard")
        assert response.status_code == 200
        data = response.json()
        assert data["discarded"] == 1
        
        print("  ✅ test_commit_discard")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Run all tests
# ============================================================
if __name__ == "__main__":
    print("P4 API Layer — Unit Tests")
    print("=" * 50)
    
    tests = [
        test_app_creation,
        test_node_endpoints,
        test_chat_endpoints,
        test_manifest_endpoints,
        test_event_endpoints,
        test_patch_status_endpoints,
        test_commit_discard,
    ]
    
    passed = 0
    failed = 0
    for test in tests:
        try:
            test()
            passed += 1
        except Exception as e:
            print(f"  ❌ {test.__name__}: {e}")
            import traceback
            traceback.print_exc()
            failed += 1
    
    print("=" * 50)
    print(f"Results: {passed} passed, {failed} failed, {passed + failed} total")
    if failed == 0:
        print("✅ ALL P4 TESTS GREEN")
    sys.exit(0 if failed == 0 else 1)
