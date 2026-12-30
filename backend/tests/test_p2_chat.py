"""
test_p2_chat.py — Unit tests for P2 Scoped Chat system.

Tests:
- AgentRouter: node_type → agent_type mapping
- ContextBuilder: scoped data loading
- ScopedChatTools: all 6 tools
- Full integration: propose_patch → validate → commit
"""

import json
import sys
import tempfile
import shutil
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.store.file_repository import FileRepository
from core.engine.patch_engine import PatchEngine
from core.engine.rbac import RBAC
from core.engine.locking import LockingEngine
from core.engine.manifest import build_manifest, rebuild_manifest
from core.engine.impact import ImpactAnalyzer
from core.engine.events import EventBus
from core.chat.agent_router import AgentRouter
from core.chat.context_builder import ContextBuilder
from core.chat.tools import ScopedChatTools
from core.chat.chat_engine import ScopedChatEngine


REGISTRY_PATH = "assets/type_registry.json"
ENVELOPE_PATH = "assets/schemas/envelope.schema.json"

# Load schemas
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


def setup_test_graph():
    """Create a temporary test graph."""
    tmpdir = tempfile.mkdtemp()
    repo = FileRepository(tmpdir)
    
    # Project
    prj = make_node("PRJ", "project", children=["CAT_CHARS", "CAT_SHOTS"])
    repo.save(prj)
    
    # Categories
    repo.save(make_node("CAT_CHARS", "category", parent="PRJ", children=["CHR_01"]))
    repo.save(make_node("CAT_SHOTS", "category", parent="PRJ", children=["SC01"]))
    
    # Character
    chr_node = make_node("CHR_01", "character", parent="CAT_CHARS",
                         data={"role": "protagonist", "demographics": "male 30s", "face_dna": "tired face"},
                         links=[{"rel": "owns", "to": "PRP_01"}],
                         title="Main Character")
    repo.save(chr_node)
    
    # Prop
    repo.save(make_node("PRP_01", "prop", parent="CAT_CHARS",
                        data={"name": "Cigarette"},
                        links=[{"rel": "owned_by", "to": "CHR_01"}],
                        title="Cigarette"))
    
    # Scene
    repo.save(make_node("SC01", "scene", parent="CAT_SHOTS",
                        data={"number": 1, "summary": "Opening scene"},
                        links=[{"rel": "features", "to": "CHR_01"}],
                        title="Opening"))
    
    # Lighting (global rule)
    repo.save(make_node("LGT_01", "lighting", 
                        data={"time_of_day": "sunrise", "key_light_kelvin": 3500},
                        title="Sunrise Light"))
    
    # Palette (global rule)
    repo.save(make_node("PAL_01", "palette",
                        data={"global_palette": [{"hex": "#2C2C2C", "name": "Charcoal", "role": "60"}]},
                        title="Main Palette"))
    
    return tmpdir, repo


# ============================================================
# Test 1: Agent Router
# ============================================================
def test_agent_router():
    router = AgentRouter(REGISTRY_PATH)
    
    # character → character_designer
    agent = router.route("character")
    assert agent == "character_designer", f"Expected character_designer, got {agent}"
    
    # shot → shot_designer
    agent = router.route("shot")
    assert agent == "shot_designer", f"Expected shot_designer, got {agent}"
    
    # environment → environment_designer
    agent = router.route("environment")
    assert agent == "environment_designer", f"Expected environment_designer, got {agent}"
    
    # Capabilities
    caps = router.get_agent_capabilities("character_designer")
    assert "character" in caps["node_types"]
    assert len(caps["write_scope"]) > 0
    
    # System prompt
    prompt = router.get_system_prompt("character_designer")
    assert "character" in prompt.lower()
    
    # Can handle
    assert router.can_handle("character_designer", "character")
    assert not router.can_handle("character_designer", "shot")
    
    print("  ✅ test_agent_router")


# ============================================================
# Test 2: Context Builder
# ============================================================
def test_context_builder():
    tmpdir, repo = setup_test_graph()
    try:
        builder = ContextBuilder(repo, REGISTRY)
        
        # Build context for CHR_01
        context = builder.build_context("CHR_01")
        
        assert context["target"]["id"] == "CHR_01"
        assert context["parent"]["id"] == "CAT_CHARS"
        assert len(context["children"]) == 0  # CHR_01 has no children in this test
        assert len(context["outgoing"]) == 1  # owns → PRP_01
        assert context["outgoing"][0]["relation"] == "owns"
        assert context["outgoing"][0]["node"]["id"] == "PRP_01"
        
        # Incoming: SC01 features CHR_01
        incoming_ids = [i["node"]["id"] for i in context["incoming"]]
        assert "SC01" in incoming_ids or "PRP_01" in incoming_ids
        
        # Global rules
        rule_types = {r["type"] for r in context["global_rules"]}
        assert "lighting" in rule_types
        assert "palette" in rule_types
        
        # Format for LLM
        text = builder.format_for_llm(context)
        assert "CHR_01" in text
        assert "Main Character" in text
        
        # Non-existent node
        context2 = builder.build_context("NONEXISTENT")
        assert "error" in context2
        
        print("  ✅ test_context_builder")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 3: Scoped Chat Tools
# ============================================================
def test_scoped_tools():
    tmpdir, repo = setup_test_graph()
    try:
        patch_engine = PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS)
        rbac_engine = RBAC(REGISTRY)
        locking_engine = LockingEngine()
        events = EventBus()
        
        tools = ScopedChatTools(
            repo=repo,
            patch_engine=patch_engine,
            rbac=rbac_engine,
            locking=locking_engine,
            impact_analyzer=ImpactAnalyzer(repo.scan_all()),
            event_bus=events,
            manifest_builder=build_manifest,
            type_registry=REGISTRY,
            agent_type="character_designer",
            focused_node_id="CHR_01"
        )
        
        # Tool 1: read_node
        node = tools.read_node("CHR_01")
        assert node["id"] == "CHR_01"
        assert node["data"]["role"] == "protagonist"
        
        # Read non-existent
        result = tools.read_node("NONEXISTENT")
        assert "error" in result
        
        # Tool 2: list_children
        children = tools.list_children("CAT_CHARS")
        assert len(children) == 1
        assert children[0]["id"] == "CHR_01"
        
        # Tool 3: propose_patch (valid)
        result = tools.propose_patch(
            "CHR_01",
            [{"op": "replace", "path": "/data/role", "value": "antagonist"}],
            reasoning="Character arc: protagonist becomes antagonist"
        )
        assert result["status"] == "pending"
        assert result["validation"] == "passed"
        assert "/data/role" in result["changed_fields"]
        
        # Tool 4: validate_patch
        result = tools.validate_patch(
            "CHR_01",
            [{"op": "replace", "path": "/data/demographics", "value": "female 40s"}]
        )
        assert result["valid"] is True
        assert "impact" in result["checks"]
        
        # Tool 5: mark_node
        result = tools.mark_node("CHR_01", "in_review")
        assert result["status"] == "ok"
        assert result["to"] == "in_review"
        
        # Try marking approved node (should lock it)
        result = tools.mark_node("CHR_01", "approved")
        assert result["locked"] is True
        
        # Try writing to locked node
        result = tools.propose_patch(
            "CHR_01",
            [{"op": "replace", "path": "/data/role", "value": "antagonist"}],
            reasoning="Should fail — locked"
        )
        assert "error" in result or result.get("applied") is False
        
        # Tool 6: get_manifest
        manifest = tools.get_manifest()
        assert manifest["total_nodes"] > 0
        assert "nodes_by_type" in manifest
        
        # Pending summary
        pending = tools.get_pending_summary()
        assert len(pending) == 1
        assert pending[0]["node_id"] == "CHR_01"
        
        # Discard
        count = tools.discard_pending()
        assert count == 1
        
        # Tool definitions
        defs = tools.get_tool_definitions()
        assert len(defs) == 6
        tool_names = {d["name"] for d in defs}
        assert tool_names == {"read_node", "list_children", "propose_patch",
                              "validate_patch", "mark_node", "get_manifest"}
        
        print("  ✅ test_scoped_tools")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 4: Full Integration — propose → validate → commit
# ============================================================
def test_full_chat_flow():
    tmpdir, repo = setup_test_graph()
    try:
        patch_engine = PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS)
        rbac_engine = RBAC(REGISTRY)
        locking_engine = LockingEngine()
        events = EventBus()
        
        tools = ScopedChatTools(
            repo=repo,
            patch_engine=patch_engine,
            rbac=rbac_engine,
            locking=locking_engine,
            impact_analyzer=ImpactAnalyzer(repo.scan_all()),
            event_bus=events,
            manifest_builder=build_manifest,
            type_registry=REGISTRY,
            agent_type="character_designer",
            focused_node_id="CHR_01"
        )
        
        # Step 1: Propose a patch
        result = tools.propose_patch(
            "CHR_01",
            [{"op": "replace", "path": "/data/role", "value": "antagonist"}],
            reasoning="Character is morally gray, not purely good"
        )
        assert result["status"] == "pending"
        
        # Step 2: Validate before committing
        validation = tools.validate_patch(
            "CHR_01",
            [{"op": "replace", "path": "/data/role", "value": "antagonist"}]
        )
        assert validation["valid"] is True
        
        # Step 3: Commit
        commits = tools.commit_pending()
        assert len(commits) == 1
        assert commits[0]["status"] == "committed"
        
        # Step 4: Verify saved
        node = repo.load("CHR_01")
        assert node["data"]["role"] == "antagonist"
        assert node["rev"] == 1
        
        # Step 5: Check events
        event_list = events.get_events()
        patched_events = [e for e in event_list if e["type"] == "node.patched"]
        assert len(patched_events) == 1
        
        print("  ✅ test_full_chat_flow")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 5: Write Scope Enforcement
# ============================================================
def test_write_scope_enforcement():
    tmpdir, repo = setup_test_graph()
    try:
        patch_engine = PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS)
        rbac_engine = RBAC(REGISTRY)
        locking_engine = LockingEngine()
        events = EventBus()
        
        tools = ScopedChatTools(
            repo=repo,
            patch_engine=patch_engine,
            rbac=rbac_engine,
            locking=locking_engine,
            impact_analyzer=ImpactAnalyzer(repo.scan_all()),
            event_bus=events,
            manifest_builder=build_manifest,
            type_registry=REGISTRY,
            agent_type="character_designer",
            focused_node_id="CHR_01"
        )
        
        # Try to modify meta (should fail — outside write scope)
        result = tools.propose_patch(
            "CHR_01",
            [{"op": "replace", "path": "/meta/created_at", "value": "2099-01-01"}],
            reasoning="Should be blocked"
        )
        assert "error" in result
        assert "scope" in result["error"].lower()
        
        # Try to modify data (should succeed — in write scope)
        result = tools.propose_patch(
            "CHR_01",
            [{"op": "add", "path": "/data/backstory", "value": "Former soldier"}],
            reasoning="Adding backstory"
        )
        assert result["status"] == "pending"
        
        print("  ✅ test_write_scope_enforcement")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 6: Chat Engine (structure test)
# ============================================================
def test_chat_engine_init():
    tmpdir, repo = setup_test_graph()
    try:
        patch_engine = PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS)
        rbac_engine = RBAC(REGISTRY)
        locking_engine = LockingEngine()
        events = EventBus()
        agent_router = AgentRouter(REGISTRY_PATH)
        context_builder = ContextBuilder(repo, REGISTRY)
        
        engine = ScopedChatEngine(
            repo=repo,
            patch_engine=patch_engine,
            rbac=rbac_engine,
            locking=locking_engine,
            impact_analyzer=ImpactAnalyzer(repo.scan_all()),
            event_bus=events,
            manifest_builder=build_manifest,
            type_registry=REGISTRY,
            agent_router=agent_router,
            context_builder=context_builder
        )
        
        # Test agent routing
        agent_type = agent_router.route("character")
        assert agent_type == "character_designer"
        
        # Test context building
        context = context_builder.build_context("CHR_01")
        assert context["target"]["id"] == "CHR_01"
        
        # Test system prompt generation
        prompt = engine._build_system_prompt(
            type("State", (), {
                "agent_type": "character_designer",
                "focused_node_id": "CHR_01",
                "iteration": 0,
                "max_iterations": 10
            })()
        )
        assert "character_designer" in prompt
        assert "CHR_01" in prompt
        
        print("  ✅ test_chat_engine_init")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Run all tests
# ============================================================
if __name__ == "__main__":
    print("P2 Scoped Chat — Unit Tests")
    print("=" * 50)
    
    tests = [
        test_agent_router,
        test_context_builder,
        test_scoped_tools,
        test_full_chat_flow,
        test_write_scope_enforcement,
        test_chat_engine_init,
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
        print("✅ ALL P2 TESTS GREEN")
    sys.exit(0 if failed == 0 else 1)
