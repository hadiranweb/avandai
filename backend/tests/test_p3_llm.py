"""
test_p3_llm.py — Unit tests for P3 LLM Integration.

Tests:
- LLMProvider (Mock + Anthropic init)
- ToolParser (parse, validate, format)
- SessionManager (create, add messages, persist)
- Full integration (chat → tool call → commit)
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
from core.engine.manifest import build_manifest
from core.engine.impact import ImpactAnalyzer
from core.engine.events import EventBus
from core.chat.agent_router import AgentRouter
from core.chat.context_builder import ContextBuilder
from core.llm.provider import (
    MockProvider, AnthropicProvider, create_provider,
    ToolDefinition, ToolCall, LLMResponse
)
from core.llm.tool_parser import ToolParser, execute_tool_call
from core.chat.session import SessionManager, Message, PendingPatch
from core.chat.chat_engine_v2 import ScopedChatEngineV2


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


def setup_test_graph():
    tmpdir = tempfile.mkdtemp()
    repo = FileRepository(tmpdir)
    
    repo.save(make_node("PRJ", "project", children=["CAT_CHARS"]))
    repo.save(make_node("CAT_CHARS", "category", parent="PRJ", children=["CHR_01"]))
    repo.save(make_node("CHR_01", "character", parent="CAT_CHARS",
                        data={"role": "protagonist", "demographics": "male 30s", "face_dna": "tired face"},
                        links=[{"rel": "owns", "to": "PRP_01"}],
                        title="Main Character"))
    repo.save(make_node("PRP_01", "prop", parent="CAT_CHARS",
                        data={"name": "Cigarette"},
                        links=[{"rel": "owned_by", "to": "CHR_01"}],
                        title="Cigarette"))
    
    return tmpdir, repo


# ============================================================
# Test 1: Mock Provider
# ============================================================
def test_mock_provider():
    mock = MockProvider()
    
    # Basic response
    response = mock.chat(
        messages=[{"role": "user", "content": "Hello"}],
        system_prompt="You are a test agent."
    )
    assert isinstance(response, LLMResponse)
    assert len(response.text) > 0
    assert not response.has_tool_calls
    
    # Pre-programmed response
    pre_programmed = MockProvider(responses=[
        LLMResponse(text="I suggest changing the role.", tool_calls=[], stop_reason="end_turn"),
        LLMResponse(
            text="I'll read the node.",
            tool_calls=[ToolCall(id="mock_1", name="read_node", arguments={"node_id": "CHR_01"})],
            stop_reason="tool_use"
        )
    ])
    
    r1 = pre_programmed.chat([{"role": "user", "content": "test"}])
    assert r1.text == "I suggest changing the role."
    assert not r1.has_tool_calls
    
    r2 = pre_programmed.chat([{"role": "user", "content": "test"}])
    assert r2.has_tool_calls
    assert r2.tool_calls[0].name == "read_node"
    
    # Call tracking
    assert pre_programmed.call_count == 2
    assert len(pre_programmed.history) == 2
    
    print("  ✅ test_mock_provider")


# ============================================================
# Test 2: Anthropic Provider Init
# ============================================================
def test_anthropic_provider_init():
    # Should fail without API key
    try:
        import os
        old_key = os.environ.pop("ANTHROPIC_API_KEY", None)
        provider = AnthropicProvider(api_key=None)
        assert False, "Should have raised ValueError"
    except ValueError as e:
        assert "ANTHROPIC_API_KEY" in str(e)
    finally:
        if old_key:
            os.environ["ANTHROPIC_API_KEY"] = old_key
    
    print("  ✅ test_anthropic_provider_init")


# ============================================================
# Test 3: Tool Parser
# ============================================================
def test_tool_parser():
    tools = [
        ToolDefinition(
            name="read_node",
            description="Read a node by ID",
            parameters={
                "type": "object",
                "properties": {
                    "node_id": {"type": "string", "description": "Node ID"}
                },
                "required": ["node_id"]
            }
        ),
        ToolDefinition(
            name="propose_patch",
            description="Propose a patch",
            parameters={
                "type": "object",
                "properties": {
                    "node_id": {"type": "string"},
                    "patch": {"type": "array"},
                    "reasoning": {"type": "string"}
                },
                "required": ["node_id", "patch"]
            }
        )
    ]
    
    parser = ToolParser(tools)
    
    # Valid tool call
    call = ToolCall(id="1", name="read_node", arguments={"node_id": "CHR_01"})
    is_valid, error = parser.validate_tool_call(call)
    assert is_valid
    assert error is None
    
    # Invalid: missing required
    call = ToolCall(id="2", name="read_node", arguments={})
    is_valid, error = parser.validate_tool_call(call)
    assert not is_valid
    assert "Missing" in error
    
    # Invalid: unknown tool
    call = ToolCall(id="3", name="nonexistent", arguments={})
    is_valid, error = parser.validate_tool_call(call)
    assert not is_valid
    assert "Unknown" in error
    
    # Parse from JSON
    call = parser.parse_from_json('{"tool": "read_node", "args": {"node_id": "CHR_01"}}')
    assert call is not None
    assert call.name == "read_node"
    assert call.arguments["node_id"] == "CHR_01"
    
    # Extract from text
    text = """I'll read the node.
```json
{"tool": "read_node", "args": {"node_id": "CHR_01"}}
```
"""
    call = parser.extract_tool_call_from_text(text)
    assert call is not None
    assert call.name == "read_node"
    
    # Format for prompt
    formatted = parser.format_tools_for_prompt()
    assert "read_node" in formatted
    assert "propose_patch" in formatted
    
    # Format instructions
    instructions = parser.format_tool_call_instruction()
    assert "tool" in instructions
    
    # Execute tool call
    tool_map = {"read_node": lambda node_id: {"id": node_id, "title": "Test"}}
    result = execute_tool_call(call, tool_map)
    assert result["id"] == "CHR_01"
    
    # Execute unknown tool
    call = ToolCall(id="4", name="unknown", arguments={})
    result = execute_tool_call(call, tool_map)
    assert "error" in result
    
    print("  ✅ test_tool_parser")


# ============================================================
# Test 4: Session Manager
# ============================================================
def test_session_manager():
    tmpdir = tempfile.mkdtemp()
    try:
        manager = SessionManager(sessions_dir=tmpdir)
        
        # Create session
        session = manager.create_session("CHR_01", "character_designer")
        assert session.focused_node_id == "CHR_01"
        assert session.agent_type == "character_designer"
        
        # Add messages
        manager.add_message(session.session_id, "user", "Hello")
        manager.add_message(session.session_id, "assistant", "Hi there!")
        
        session = manager.get_session(session.session_id)
        assert len(session.messages) == 2
        assert session.messages[0].content == "Hello"
        
        # Add pending patch
        manager.add_pending_patch(
            session.session_id,
            node_id="CHR_01",
            patch=[{"op": "replace", "path": "/data/role", "value": "antagonist"}],
            reasoning="Character arc",
            agent_type="character_designer"
        )
        
        session = manager.get_session(session.session_id)
        assert len(session.pending_patches) == 1
        assert session.pending_patches[0].node_id == "CHR_01"
        
        # Get context messages
        ctx = manager.get_context_messages(session.session_id)
        assert len(ctx) == 2
        assert ctx[0]["role"] == "user"
        
        # List sessions
        sessions = manager.list_sessions()
        assert len(sessions) == 1
        
        # Persistence: reload
        manager2 = SessionManager(sessions_dir=tmpdir)
        session2 = manager2.get_session(session.session_id)
        assert session2 is not None
        assert len(session2.messages) == 2
        assert len(session2.pending_patches) == 1
        
        # Clear pending
        count = manager.clear_pending_patches(session.session_id)
        assert count == 1
        session = manager.get_session(session.session_id)
        assert len(session.pending_patches) == 0
        
        # Delete session
        assert manager.delete_session(session.session_id)
        assert manager.get_session(session.session_id) is None
        
        print("  ✅ test_session_manager")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 5: Provider Factory
# ============================================================
def test_provider_factory():
    import os
    
    # Mock provider
    provider = create_provider("mock")
    assert isinstance(provider, MockProvider)
    assert provider.name() == "mock"
    
    # Auto without API key → Mock
    old_key = os.environ.pop("ANTHROPIC_API_KEY", None)
    try:
        provider = create_provider("auto")
        assert isinstance(provider, MockProvider)
    finally:
        if old_key:
            os.environ["ANTHROPIC_API_KEY"] = old_key
    
    # Unknown provider
    try:
        create_provider("unknown_provider")
        assert False, "Should have raised"
    except ValueError:
        pass
    
    print("  ✅ test_provider_factory")


# ============================================================
# Test 6: Full Integration (V2 Engine with Mock LLM)
# ============================================================
def test_full_integration_v2():
    tmpdir, repo = setup_test_graph()
    sessions_dir = tempfile.mkdtemp()
    try:
        patch_engine = PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS)
        rbac_engine = RBAC(REGISTRY)
        locking_engine = LockingEngine()
        events = EventBus()
        
        # Mock LLM that makes a tool call then responds
        mock_llm = MockProvider(responses=[
            # First call: LLM decides to read the node
            LLMResponse(
                text="Let me read the character node first.",
                tool_calls=[ToolCall(
                    id="mock_1",
                    name="read_node",
                    arguments={"node_id": "CHR_01"}
                )],
                stop_reason="tool_use"
            ),
            # Second call: LLM responds with analysis
            LLMResponse(
                text="Based on the character data, I recommend adding a backstory field to give more depth to the protagonist. The current description is solid but could benefit from motivation details.",
                tool_calls=[],
                stop_reason="end_turn"
            )
        ])
        
        engine = ScopedChatEngineV2(
            repo=repo,
            patch_engine=patch_engine,
            rbac=rbac_engine,
            locking=locking_engine,
            impact_analyzer=ImpactAnalyzer(repo.scan_all()),
            event_bus=events,
            manifest_builder=build_manifest,
            type_registry=REGISTRY,
            llm_provider=mock_llm,
            sessions_dir=sessions_dir
        )
        
        # Chat
        result = engine.chat("CHR_01", "How can I improve this character?")
        
        assert "error" not in result
        assert result["agent_type"] == "character_designer"
        assert result["session_id"] is not None
        assert result["iterations"] == 2  # 1 tool call + 1 response
        assert len(result["tool_calls"]) == 1
        assert result["tool_calls"][0]["tool"] == "read_node"
        assert "backstory" in result["response"]
        
        # Continue session
        result2 = engine.chat(
            "CHR_01",
            "Good suggestion. Please propose a patch.",
            session_id=result["session_id"]
        )
        
        assert "error" not in result2
        assert result2["session_id"] == result["session_id"]
        
        # List sessions
        sessions = engine.list_sessions()
        assert len(sessions) == 1
        assert sessions[0]["focused_node_id"] == "CHR_01"
        
        print("  ✅ test_full_integration_v2")
    finally:
        shutil.rmtree(tmpdir)
        shutil.rmtree(sessions_dir)


# ============================================================
# Test 7: System Prompt Loading
# ============================================================
def test_system_prompts():
    tmpdir, repo = setup_test_graph()
    sessions_dir = tempfile.mkdtemp()
    try:
        engine = ScopedChatEngineV2(
            repo=repo,
            patch_engine=PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS),
            rbac=RBAC(REGISTRY),
            locking=LockingEngine(),
            impact_analyzer=ImpactAnalyzer(repo.scan_all()),
            event_bus=EventBus(),
            manifest_builder=build_manifest,
            type_registry=REGISTRY,
            llm_provider=MockProvider(),
            sessions_dir=sessions_dir
        )
        
        # Check prompts loaded
        assert "base" in engine.prompts
        assert "character_designer" in engine.prompts
        assert "shot_designer" in engine.prompts
        
        # Check prompt content
        assert "property-graph" in engine.prompts["base"].lower()
        assert "character" in engine.prompts["character_designer"].lower()
        
        # Build full prompt
        context_text = "Target: CHR_01 (character)"
        full_prompt = engine._build_system_prompt("character_designer", context_text)
        assert "property-graph" in full_prompt.lower()
        assert "Character Designer" in full_prompt
        assert "CHR_01" in full_prompt
        
        print("  ✅ test_system_prompts")
    finally:
        shutil.rmtree(tmpdir)
        shutil.rmtree(sessions_dir)


# ============================================================
# Test 8: Commit Pending Patches via V2 Engine
# ============================================================
def test_commit_via_v2():
    tmpdir, repo = setup_test_graph()
    sessions_dir = tempfile.mkdtemp()
    try:
        patch_engine = PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS)
        events = EventBus()
        
        engine = ScopedChatEngineV2(
            repo=repo,
            patch_engine=patch_engine,
            rbac=RBAC(REGISTRY),
            locking=LockingEngine(),
            impact_analyzer=ImpactAnalyzer(repo.scan_all()),
            event_bus=events,
            manifest_builder=build_manifest,
            type_registry=REGISTRY,
            llm_provider=MockProvider(),
            sessions_dir=sessions_dir
        )
        
        # Create session and add pending patch directly
        session = engine.session_manager.create_session("CHR_01", "character_designer")
        engine.session_manager.add_pending_patch(
            session.session_id,
            node_id="CHR_01",
            patch=[{"op": "replace", "path": "/data/role", "value": "antagonist"}],
            reasoning="Morally gray character",
            agent_type="character_designer"
        )
        
        # Commit
        results = engine.commit_all(session.session_id)
        assert len(results) == 1
        assert results[0]["status"] == "committed"
        assert results[0]["new_rev"] == 1
        
        # Verify saved
        node = repo.load("CHR_01")
        assert node["data"]["role"] == "antagonist"
        
        # Pending patches cleared
        session = engine.session_manager.get_session(session.session_id)
        assert len(session.pending_patches) == 0
        
        # Events emitted
        event_list = events.get_events()
        patched = [e for e in event_list if e["type"] == "node.patched"]
        assert len(patched) == 1
        
        print("  ✅ test_commit_via_v2")
    finally:
        shutil.rmtree(tmpdir)
        shutil.rmtree(sessions_dir)


# ============================================================
# Run all tests
# ============================================================
if __name__ == "__main__":
    print("P3 LLM Integration — Unit Tests")
    print("=" * 50)
    
    tests = [
        test_mock_provider,
        test_anthropic_provider_init,
        test_tool_parser,
        test_session_manager,
        test_provider_factory,
        test_full_integration_v2,
        test_system_prompts,
        test_commit_via_v2,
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
        print("✅ ALL P3 TESTS GREEN")
    sys.exit(0 if failed == 0 else 1)
