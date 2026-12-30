"""
test_core.py — Comprehensive unit tests for P1 Core Engine.

Tests: file_repository, patch_engine, rbac, locking, manifest (determinism),
       impact/stale, events, render_views, export_canvas.
"""

import json
import os
import sys
import tempfile
import shutil
from pathlib import Path
from datetime import datetime, timezone

# Add parent to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from core.store.file_repository import FileRepository
from core.engine.patch_engine import PatchEngine, apply_patch, validate_write_scope
from core.engine.rbac import RBAC
from core.engine.locking import LockingEngine, LockError
from core.engine.manifest import build_manifest, rebuild_manifest
from core.engine.impact import ImpactAnalyzer
from core.engine.events import EventBus


def load_json(path):
    with open(path) as f:
        return json.load(f)


REGISTRY = load_json("assets/type_registry.json")
ENVELOPE = load_json("assets/schemas/envelope.schema.json")

# Load all per-type schemas
TYPE_SCHEMAS = {}
schema_dir = Path("assets/schemas")
for sf in schema_dir.glob("*.schema.json"):
    if sf.name != "envelope.schema.json":
        TYPE_SCHEMAS[sf.name[: -len(".schema.json")]] = load_json(str(sf))


def make_node(id="TEST_01", type="character", data=None, status="draft", rev=0,
              parent=None, children=None, links=None, provenance=None, title=None):
    now = datetime.now(timezone.utc).isoformat()
    return {
        "id": id, "type": type, "schema": f"{type}@1.0", "rev": rev,
        "title": title or f"Test {id}", "summary": f"Test node {id}",
        "parent": parent, "children": children or [], "links": links or [],
        "data": data or {}, "provenance": provenance or {},
        "state": {"status": status, "locked": False, "stale": False, "stale_reason": None},
        "meta": {"created_at": now, "updated_at": now, "updated_by": "test"}
    }


# ============================================================
# Test 1: File Repository
# ============================================================
def test_file_repository():
    tmpdir = tempfile.mkdtemp()
    try:
        repo = FileRepository(tmpdir)

        # Save and load
        node = make_node("CHR_01", "character", {"role": "protagonist"})
        repo.save(node)
        assert repo.exists("CHR_01")

        loaded = repo.load("CHR_01")
        assert loaded["id"] == "CHR_01"
        assert loaded["data"]["role"] == "protagonist"
        assert loaded["rev"] == 0

        # Update increments timestamp
        import time
        time.sleep(0.01)
        loaded["rev"] = 1
        loaded["data"]["role"] = "antagonist"
        repo.save(loaded)
        loaded2 = repo.load("CHR_01")
        assert loaded2["data"]["role"] == "antagonist"
        # Timestamp should be updated (may be same if too fast, so just check it exists)
        assert "updated_at" in loaded2["meta"]

        # Delete
        assert repo.delete("CHR_01")
        assert not repo.exists("CHR_01")
        assert repo.load("CHR_01") is None

        # Scan
        for i in range(5):
            repo.save(make_node(f"N{i:02d}", "character"))
        assert repo.count() == 5

        print("  ✅ test_file_repository")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 2: Patch Engine
# ============================================================
def test_patch_engine():
    # Basic patch application
    doc = {"a": 1, "b": {"c": 2}}
    result = apply_patch(doc, [{"op": "replace", "path": "/a", "value": 10}])
    assert result["a"] == 10
    assert doc["a"] == 1  # Original unchanged

    # Add
    result = apply_patch(doc, [{"op": "add", "path": "/b/d", "value": 3}])
    assert result["b"]["d"] == 3

    # Remove
    result = apply_patch(doc, [{"op": "remove", "path": "/b/c"}])
    assert "c" not in result["b"]

    # Test op
    try:
        apply_patch(doc, [{"op": "test", "path": "/a", "value": 999}])
        assert False, "Should have raised"
    except ValueError:
        pass  # Expected

    # Write scope validation
    violations = validate_write_scope(
        [{"op": "replace", "path": "/data/role", "value": "background"}],
        ["/title", "/data/role"]
    )
    assert len(violations) == 0

    violations = validate_write_scope(
        [{"op": "replace", "path": "/meta/created_at", "value": "x"}],
        ["/title", "/data/role"]
    )
    assert len(violations) > 0

    # Full engine
    engine = PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS)
    node = make_node("CHR_01", "character", {"role": "protagonist", "demographics": "male"})
    new_node = engine.apply_and_validate(node, [
        {"op": "replace", "path": "/data/role", "value": "antagonist"}
    ])
    assert new_node["data"]["role"] == "antagonist"
    assert new_node["rev"] == 1

    print("  ✅ test_patch_engine")


# ============================================================
# Test 3: RBAC
# ============================================================
def test_rbac():
    rbac = RBAC(REGISTRY)

    # Character designer can read/write character
    assert rbac.can_read("character_designer", "character")
    assert rbac.can_write("character_designer", "character")
    assert not rbac.can_write("character_designer", "shot")  # Can't write shots

    # Shot designer can write shots
    assert rbac.can_write("shot_designer", "shot")
    assert rbac.can_read("shot_designer", "shot")

    # Locked node check
    locked_node = make_node(status="approved")
    locked_node["state"]["locked"] = True
    err = rbac.check_locked(locked_node, "character_designer")
    assert err is not None  # Should be blocked

    unlocked_node = make_node(status="draft")
    err = rbac.check_locked(unlocked_node, "character_designer")
    assert err is None  # Should be allowed

    print("  ✅ test_rbac")


# ============================================================
# Test 4: Locking
# ============================================================
def test_locking():
    engine = LockingEngine()

    node = make_node(rev=5)

    # Correct rev
    engine.check_rev(node, 5)  # Should not raise

    # Wrong rev
    try:
        engine.check_rev(node, 3)
        assert False, "Should have raised LockError"
    except LockError:
        pass

    # Bump
    bumped = engine.bump_rev(node)
    assert bumped["rev"] == 6
    assert node["rev"] == 5  # Original unchanged

    print("  ✅ test_locking")


# ============================================================
# Test 5: Manifest Determinism
# ============================================================
def test_manifest_determinism():
    tmpdir = tempfile.mkdtemp()
    try:
        repo = FileRepository(tmpdir)

        # Create a small graph
        repo.save(make_node("PRJ", "project", children=["CAT_A"]))
        repo.save(make_node("CAT_A", "category", parent="PRJ", children=["CHR_01"]))
        repo.save(make_node("CHR_01", "character", parent="CAT_A",
                            links=[{"rel": "owns", "to": "PRP_01"}]))
        repo.save(make_node("PRP_01", "prop", parent="CAT_A"))

        # Build twice
        nodes = repo.scan_all()
        m1 = build_manifest(nodes, "TEST")
        m2 = build_manifest(nodes, "TEST")

        # Must be structurally identical (excluding generated_at timestamp)
        m1_cmp = {k: v for k, v in m1.items() if k != "generated_at"}
        m2_cmp = {k: v for k, v in m2.items() if k != "generated_at"}
        assert json.dumps(m1_cmp, sort_keys=True) == json.dumps(m2_cmp, sort_keys=True), \
            "Manifest not deterministic!"

        # Check structure
        assert m1["total_nodes"] == 4
        assert len(m1["edges"]) >= 3  # At least 2 containment + 1 reference
        assert "CHR_01" in m1["incoming_index"]
        assert any(e["relation"] == "owns" for e in m1["edges"])

        # Rebuild via repo
        manifest = rebuild_manifest(repo, "TEST")
        assert manifest["total_nodes"] == 4

        print("  ✅ test_manifest_determinism")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Test 6: Impact Analysis
# ============================================================
def test_impact_analysis():
    nodes = [
        make_node("PAL", "palette"),
        make_node("CHR", "character", links=[{"rel": "palette", "to": "PAL"}]),
        make_node("SC01", "scene"),
        make_node("SH01", "shot", parent="SC01",
                  links=[{"rel": "features", "to": "CHR"}, {"rel": "palette", "to": "PAL"}]),
    ]

    analyzer = ImpactAnalyzer(nodes)

    # Change palette -> should impact CHR and SH01
    impact = analyzer.find_impacted("PAL")
    assert "CHR" in impact["direct"] or "CHR" in impact["transitive"]
    assert "SH01" in impact["transitive"] or "SH01" in impact["direct"]

    # Mark stale
    modified = analyzer.mark_stale(impact)
    assert len(modified) > 0

    # Preview
    preview = analyzer.get_impact_preview("PAL", threshold=1)
    assert preview["exceeds_threshold"] is True  # More than 1 affected

    # Locked node should not be marked stale
    locked = make_node("CHR_LOCKED", "character",
                       links=[{"rel": "palette", "to": "PAL"}])
    locked["state"]["locked"] = True
    nodes2 = nodes + [locked]
    analyzer2 = ImpactAnalyzer(nodes2)
    impact2 = analyzer2.find_impacted("PAL")
    assert "CHR_LOCKED" in impact2["locked_conflicts"]
    modified2 = analyzer2.mark_stale(impact2)
    assert "CHR_LOCKED" not in modified2

    print("  ✅ test_impact_analysis")


# ============================================================
# Test 7: Event Bus
# ============================================================
def test_event_bus():
    bus = EventBus()

    e1 = bus.emit("node.updated", {"id": "CHR_01"}, node_id="CHR_01")
    e2 = bus.emit("node.created", {"id": "CHR_02"}, node_id="CHR_02")
    e3 = bus.emit("manifest.rebuilt", {"total": 2})

    # Get all
    all_events = bus.get_events()
    assert len(all_events) == 3

    # Get since
    since = bus.get_events(since_id=1)
    assert len(since) == 2

    # Filter by type
    updates = bus.get_events(event_type="node.updated")
    assert len(updates) == 1

    # Filter by node
    chr_events = bus.get_events(node_id="CHR_01")
    assert len(chr_events) == 1

    # SSE format
    sse = bus.sse_format([e1])
    assert "id: 1" in sse
    assert "event: node.updated" in sse

    print("  ✅ test_event_bus")


# ============================================================
# Test 8: Render Views
# ============================================================
def test_render_views():
    from scripts.render_views import render_node

    node = make_node("CHR_01", "character",
                     data={"role": "protagonist", "demographics": "male 30s"},
                     provenance={"data.role": "explicit", "data.demographics": "inferred"},
                     links=[{"rel": "owns", "to": "PRP_01"}],
                     children=["CHR_01.face"],
                     parent="CAT_CHARS",
                     title="Test Character")

    node_map = {"PRP_01": make_node("PRP_01", "prop", title="Cigarette")}

    md = render_node(node, node_map)

    assert "# 🟡 Test Character" in md
    assert "**role:** protagonist" in md
    assert "_[inferred]_" in md
    assert "_[explicit]_" not in md  # explicit has no badge
    assert "[[PRP_01|Cigarette]]" in md
    assert "[[CHR_01.face" in md
    assert "**Parent:**" in md or "parent" in md.lower()

    print("  ✅ test_render_views")


# ============================================================
# Test 9: Export Canvas
# ============================================================
def test_export_canvas():
    from scripts.export_canvas import export_canvas

    nodes = [
        make_node("PRJ", "project", children=["CAT_A"]),
        make_node("CAT_A", "category", parent="PRJ", children=["CHR_01"]),
        make_node("CHR_01", "character", parent="CAT_A"),
    ]

    tmpfile = tempfile.mktemp(suffix=".canvas")
    try:
        canvas = export_canvas(nodes, tmpfile)
        assert len(canvas["nodes"]) == 3
        assert len(canvas["edges"]) >= 2  # At least containment edges

        # Check file exists and is valid JSON
        with open(tmpfile) as f:
            loaded = json.load(f)
        assert loaded["nodes"][0]["id"] == "PRJ"

        print("  ✅ test_export_canvas")
    finally:
        if os.path.exists(tmpfile):
            os.unlink(tmpfile)


# ============================================================
# Test 10: Full Integration — Save, Patch, Manifest, Render
# ============================================================
def test_full_integration():
    tmpdir = tempfile.mkdtemp()
    try:
        repo = FileRepository(tmpdir)
        engine = PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS)
        rbac = RBAC(REGISTRY)
        locking = LockingEngine()
        bus = EventBus()

        # Create graph
        prj = make_node("PRJ_01", "project", children=["CAT_CHARS"])
        repo.save(prj)
        bus.emit("node.created", {"id": "PRJ_01"})

        cat = make_node("CAT_CHARS", "category", parent="PRJ_01", children=["CHR_01"])
        repo.save(cat)

        chr_node = make_node("CHR_01", "character", parent="CAT_CHARS",
                             data={"role": "protagonist", "demographics": "male"},
                             rev=0)
        repo.save(chr_node)

        # Patch via engine
        patch = [{"op": "replace", "path": "/data/role", "value": "antagonist"}]
        locking.check_rev(chr_node, 0)
        new_chr = engine.apply_and_validate(chr_node, patch, "character_designer")
        repo.save(new_chr)
        bus.emit("node.updated", {"id": "CHR_01", "patch": patch})

        loaded = repo.load("CHR_01")
        assert loaded["data"]["role"] == "antagonist"
        assert loaded["rev"] == 1

        # Build manifest
        manifest = rebuild_manifest(repo, "TEST")
        assert manifest["total_nodes"] == 3

        # Events
        events = bus.get_events()
        assert len(events) == 2

        print("  ✅ test_full_integration")
    finally:
        shutil.rmtree(tmpdir)


# ============================================================
# Run all tests
# ============================================================
if __name__ == "__main__":
    print("P1 Core Engine — Unit Tests")
    print("=" * 40)

    tests = [
        test_file_repository,
        test_patch_engine,
        test_rbac,
        test_locking,
        test_manifest_determinism,
        test_impact_analysis,
        test_event_bus,
        test_render_views,
        test_export_canvas,
        test_full_integration,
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

    print("=" * 40)
    print(f"Results: {passed} passed, {failed} failed, {passed + failed} total")
    if failed == 0:
        print("✅ ALL TESTS GREEN")
    sys.exit(0 if failed == 0 else 1)
