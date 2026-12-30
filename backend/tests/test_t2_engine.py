"""
test_t2_engine.py — T2 acceptance tests (PARDEKHAN-MVP-001).

Acceptance criteria:
  - forbidden path rejected
  - rev conflict returns 409
  - locked node rejected
  - id mutation rejected
  - manifest byte-identical on rebuild
  - stale cascade correct

Every scenario runs against BOTH backends:
  - FileRepository      (always)
  - PostgresRepository  (when AVANDAI_DATABASE_URL / default DSN is reachable)
"""

import json
import os
import shutil
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from core.store.file_repository import FileRepository
from core.store.postgres_repository import PostgresRepository, DEFAULT_DSN
from core.engine.patch_engine import PatchEngine
from core.engine.rbac import RBAC
from core.engine.locking import LockingEngine
from core.engine.events import EventBus
from core.engine.manifest import build_manifest, rebuild_manifest, manifest_bytes
from core.engine.commit_pipeline import CommitPipeline, CommitError

ASSETS = BACKEND / "assets"
REGISTRY = json.loads((ASSETS / "type_registry.json").read_text(encoding="utf-8"))
ENVELOPE = json.loads((ASSETS / "schemas" / "envelope.schema.json").read_text(encoding="utf-8"))
TYPE_SCHEMAS = {}
for sf in (ASSETS / "schemas").glob("*.schema.json"):
    if sf.name != "envelope.schema.json":
        TYPE_SCHEMAS[sf.name[: -len(".schema.json")]] = json.loads(sf.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- helpers

def make_node(id, type, data=None, status="draft", rev=0, parent=None,
              children=None, links=None, locked=False, title=None):
    now = datetime.now(timezone.utc).isoformat()
    return {
        "id": id, "type": type, "schema": f"{type}@1.0", "rev": rev,
        "title": title or f"Test {id}", "summary": f"Test node {id}",
        "parent": parent, "children": children or [], "links": links or [],
        "data": data or {}, "provenance": {},
        "state": {"status": status, "locked": locked, "stale": False, "stale_reason": None},
        "meta": {"created_at": now, "updated_at": now, "updated_by": "test"},
    }


def make_engine(repo, project_id):
    return CommitPipeline(
        repo=repo,
        patch_engine=PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS),
        rbac=RBAC(REGISTRY),
        locking=LockingEngine(),
        events=EventBus(),
        project_id=project_id,
    )


def seed_graph(repo):
    """PRJ > CAT > {PAL, CHR, SH01, LCK}
    CHR --palette--> PAL      (character depends on palette)
    SH01 --features--> CHR    (shot depends on character -> transitive from PAL)
    LCK  --palette--> PAL     (locked dependent: must not be marked stale)
    """
    repo.save(make_node("PRJ", "project", children=["CAT"]))
    repo.save(make_node("CAT", "category", parent="PRJ", children=["PAL", "CHR", "SC01", "LCK"]))
    repo.save(make_node("PAL", "palette", parent="CAT",
                        data={"global_palette": ["#aa5533"]}))
    repo.save(make_node("CHR", "character", parent="CAT",
                        data={"role": "protagonist"},
                        links=[{"rel": "palette", "to": "PAL"}]))
    repo.save(make_node("SC01", "scene", parent="CAT", children=["SH01"],
                        data={"number": 1}))
    repo.save(make_node("SH01", "shot", parent="SC01",
                        data={"order": 1, "shot_size": "MS"},
                        links=[{"rel": "features", "to": "CHR"}]))
    repo.save(make_node("LCK", "character", parent="CAT", locked=True,
                        data={"role": "background"},
                        links=[{"rel": "palette", "to": "PAL"}]))


# ---------------------------------------------------------------- backends

class Backend:
    def __init__(self, name, repo, cleanup):
        self.name = name
        self.repo = repo
        self._cleanup = cleanup

    def close(self):
        self._cleanup()


def file_backend():
    tmp = tempfile.mkdtemp()
    repo = FileRepository(tmp)
    return Backend("file", repo, lambda: shutil.rmtree(tmp, ignore_errors=True))


def pg_backend():
    """Returns None if Postgres is unreachable."""
    dsn = os.environ.get("AVANDAI_DATABASE_URL", DEFAULT_DSN)
    project_id = f"t2test_{uuid.uuid4().hex[:10]}"
    try:
        repo = PostgresRepository(dsn=dsn, project_id=project_id)
    except Exception as e:  # noqa: BLE001
        print(f"  (postgres unavailable, skipping: {e.__class__.__name__})")
        return None

    def cleanup():
        with repo._conn.cursor() as cur:
            cur.execute("DELETE FROM avandai_nodes WHERE project_id = %s", (project_id,))
            cur.execute("DELETE FROM avandai_manifest WHERE project_id = %s", (project_id,))
        repo.close()

    return Backend("postgres", repo, cleanup)


def all_backends():
    backends = [file_backend()]
    pg = pg_backend()
    if pg:
        backends.append(pg)
    return backends


def run_for_each_backend(name, scenario):
    for be in all_backends():
        try:
            scenario(be)
            print(f"  ✅ {name} [{be.name}]")
        finally:
            be.close()


# ---------------------------------------------------------------- scenarios

def scenario_forbidden_path(be):
    """Character designer may not write outside character write_scope."""
    seed_graph(be.repo)
    eng = make_engine(be.repo, "t2")
    # /data/shot_size belongs to shot, not character -> forbidden for character_designer
    try:
        eng.commit("CHR", [{"op": "replace", "path": "/data/shot_size", "value": "CU"}],
                   agent_type="character_designer", expected_rev=0)
        raise AssertionError("forbidden path was accepted")
    except CommitError as e:
        assert e.status_code == 400, e.status_code
        assert "scope" in e.message.lower(), e.message
    # Nothing was written
    assert be.repo.load("CHR")["rev"] == 0
    assert "shot_size" not in be.repo.load("CHR")["data"]

    # Wrong agent for node type -> RBAC 403
    try:
        eng.commit("CHR", [{"op": "replace", "path": "/data/role", "value": "background"}],
                   agent_type="shot_designer", expected_rev=0)
        raise AssertionError("wrong agent was allowed")
    except CommitError as e:
        assert e.status_code == 403, e.status_code

    # Allowed path succeeds and bumps rev
    res = eng.commit("CHR", [{"op": "replace", "path": "/data/role", "value": "antagonist"}],
                     agent_type="character_designer", expected_rev=0)
    assert res["new_rev"] == 1
    assert be.repo.load("CHR")["data"]["role"] == "antagonist"


def scenario_rev_conflict(be):
    """Stale If-Match rev -> 409, nothing written."""
    seed_graph(be.repo)
    eng = make_engine(be.repo, "t2")
    eng.commit("CHR", [{"op": "replace", "path": "/data/role", "value": "supporting"}],
               agent_type="character_designer", expected_rev=0)  # rev -> 1
    try:
        eng.commit("CHR", [{"op": "replace", "path": "/data/role", "value": "ensemble"}],
                   agent_type="character_designer", expected_rev=0)  # stale
        raise AssertionError("rev conflict not detected")
    except CommitError as e:
        assert e.status_code == 409, e.status_code
    node = be.repo.load("CHR")
    assert node["rev"] == 1
    assert node["data"]["role"] == "supporting", "conflicting write leaked to storage"


def scenario_locked_node(be):
    """Locked node rejects agent writes (403); user-locked flag is honored."""
    seed_graph(be.repo)
    eng = make_engine(be.repo, "t2")
    try:
        eng.commit("LCK", [{"op": "replace", "path": "/data/role", "value": "protagonist"}],
                   agent_type="character_designer", expected_rev=0)
        raise AssertionError("locked node was modified")
    except CommitError as e:
        assert e.status_code == 403, e.status_code
        assert "locked" in e.message.lower()
    assert be.repo.load("LCK")["data"]["role"] == "background"

    # Approved (not locked) node is also protected from agents
    approved = make_node("CHR_APP", "character", status="approved",
                         data={"role": "x"})
    be.repo.save(approved)
    try:
        eng.commit("CHR_APP", [{"op": "replace", "path": "/data/role", "value": "supporting"}],
                   agent_type="character_designer", expected_rev=0)
        raise AssertionError("approved node was modified by agent")
    except CommitError as e:
        assert e.status_code == 403, e.status_code


def scenario_id_mutation(be):
    """Node id is immutable — engine-level guard (no write-scope shortcut)."""
    seed_graph(be.repo)
    pe = PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS)
    node = be.repo.load("CHR")
    # agent_type=None skips write-scope, so only the identity guard can reject this
    try:
        pe.apply_and_validate(node, [{"op": "replace", "path": "/id", "value": "CHR_HIJACK"}],
                              agent_type=None)
        raise AssertionError("id mutation accepted")
    except ValueError as e:
        assert "immutable" in str(e).lower(), str(e)

    # Through the pipeline it is also rejected and storage is untouched
    eng = make_engine(be.repo, "t2")
    try:
        eng.commit("CHR", [{"op": "replace", "path": "/id", "value": "CHR_HIJACK"}],
                   agent_type="character_designer", expected_rev=0)
        raise AssertionError("id mutation accepted by pipeline")
    except CommitError as e:
        assert e.status_code == 400
    assert be.repo.load("CHR") is not None
    assert be.repo.load("CHR_HIJACK") is None


def scenario_graph_validation(be):
    """Referential integrity: dangling parent/child/link targets are reported.

    `links` is not in any type's write_scope, so an agent patch cannot reach
    this check through commit(); it is exercised directly on the candidate node
    (the same function the pipeline calls at step 3).
    """
    seed_graph(be.repo)
    eng = make_engine(be.repo, "t2")
    candidate = be.repo.load("CHR")
    candidate["links"] = candidate["links"] + [{"rel": "palette", "to": "PAL_MISSING"}]
    candidate["children"] = ["GHOST_CHILD"]
    errors = eng._validate_graph_refs(candidate)
    assert any("PAL_MISSING" in e for e in errors), errors
    assert any("GHOST_CHILD" in e for e in errors), errors
    # A fully valid candidate yields no errors
    assert eng._validate_graph_refs(be.repo.load("CHR")) == []
    assert be.repo.load("CHR")["rev"] == 0


def scenario_manifest_byte_identical(be):
    """Rebuilding the manifest from unchanged nodes yields identical bytes."""
    seed_graph(be.repo)
    rebuild_manifest(be.repo, "t2")
    if be.name == "file":
        path = be.repo.root / "_index" / "graph.manifest.json"
        first = path.read_bytes()
        rebuild_manifest(be.repo, "t2")
        second = path.read_bytes()
    else:
        first = manifest_bytes(be.repo.load_manifest())
        rebuild_manifest(be.repo, "t2")
        second = manifest_bytes(be.repo.load_manifest())
    assert first == second, "manifest bytes differ on rebuild"

    # Pure function: same nodes -> same bytes, regardless of input order
    nodes = be.repo.scan_all()
    b1 = manifest_bytes(build_manifest(nodes, "t2"))
    b2 = manifest_bytes(build_manifest(list(reversed(nodes)), "t2"))
    assert b1 == b2, "manifest depends on input order"


def scenario_stale_cascade(be):
    """Changing PAL marks CHR (direct) and SH01 (transitive) stale,
    skips locked LCK, and does not propagate through LCK."""
    seed_graph(be.repo)
    eng = make_engine(be.repo, "t2")
    res = eng.commit("PAL", [{"op": "replace", "path": "/data/global_palette",
                              "value": [{"hex": "#001122", "name": "Night", "role": "60"}]}],
                     agent_type="color_designer", expected_rev=0)

    assert res["stale_propagated"] == ["CHR", "SH01"], res["stale_propagated"]

    chr_ = be.repo.load("CHR")
    sh01 = be.repo.load("SH01")
    lck = be.repo.load("LCK")
    pal = be.repo.load("PAL")

    assert chr_["state"]["stale"] is True
    assert chr_["state"]["stale_reason"] == "Upstream change in PAL"
    assert sh01["state"]["stale"] is True, "transitive dependent not stale"
    assert lck["state"]["stale"] is False, "locked node was marked stale"
    assert pal["state"]["stale"] is False, "changed node marked stale itself"
    assert pal["rev"] == 1

    # The STORED manifest must reflect stale flags (not just a fresh rebuild)
    stored = be.repo.load_manifest()
    by_id = {n["id"]: n for n in stored["nodes"]}
    assert by_id["CHR"]["stale"] is True, "stored manifest lags stale propagation"
    assert by_id["SH01"]["stale"] is True
    assert by_id["LCK"]["stale"] is False
    assert by_id["PAL"]["stale"] is False


def scenario_event_emitted(be):
    seed_graph(be.repo)
    eng = make_engine(be.repo, "t2")
    eng.commit("CHR", [{"op": "replace", "path": "/data/role", "value": "ensemble"}],
               agent_type="character_designer", expected_rev=0, reasoning="test")
    evs = eng.events.get_events(event_type="node.patched")
    assert len(evs) == 1
    assert evs[0]["data"]["by"] == "character_designer"
    assert evs[0]["data"]["new_rev"] == 1


def scenario_atomic_failure_no_partial_write(be):
    """A failing patch must leave every node untouched (no partial writes)."""
    seed_graph(be.repo)
    before = {n["id"]: json.dumps(n, sort_keys=True) for n in be.repo.scan_all()}
    eng = make_engine(be.repo, "t2")
    try:
        eng.commit("CHR", [
            {"op": "replace", "path": "/data/role", "value": "protagonist"},
            {"op": "replace", "path": "/data/shot_size", "value": "bad"},  # forbidden
        ], agent_type="character_designer", expected_rev=0)
        raise AssertionError("should have failed")
    except CommitError:
        pass
    after = {n["id"]: json.dumps(n, sort_keys=True) for n in be.repo.scan_all()}
    assert before == after, "partial write detected"


def scenario_status_lifecycle(be):
    """draft -> in_review -> approved (locks node) -> draft; illegal jump 400; rev bumps."""
    seed_graph(be.repo)
    eng = make_engine(be.repo, "t2")
    r = eng.change_status("CHR", "in_review", agent_type="user", expected_rev=0)
    assert r["new_rev"] == 1 and r["status"] == "in_review"
    r = eng.change_status("CHR", "approved", agent_type="user", expected_rev=1)
    assert r["locked"] is True
    node = be.repo.load("CHR")
    assert node["state"]["status"] == "approved" and node["state"]["locked"] is True
    try:
        eng.change_status("CHR", "in_review", agent_type="user", expected_rev=2)
        raise AssertionError("illegal transition accepted")
    except CommitError as e:
        assert e.status_code == 400
    # Legal transition (approved -> draft) but stale If-Match rev -> 409
    try:
        eng.change_status("CHR", "draft", agent_type="user", expected_rev=1)
        raise AssertionError("stale rev accepted")
    except CommitError as e:
        assert e.status_code == 409, e.status_code
    assert be.repo.load("CHR")["rev"] == 2
    evs = eng.events.get_events(event_type="node.status_changed")
    assert [e["data"]["to"] for e in evs] == ["in_review", "approved"]


def scenario_chat_tools_use_pipeline(be):
    """ScopedChatTools.commit_pending goes through the pipeline: RBAC, rev, events."""
    from core.chat.tools import ScopedChatTools
    from core.engine.impact import ImpactAnalyzer
    seed_graph(be.repo)
    tools = ScopedChatTools(
        repo=be.repo, patch_engine=PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS),
        rbac=RBAC(REGISTRY), locking=LockingEngine(),
        impact_analyzer=ImpactAnalyzer(be.repo.scan_all()), event_bus=EventBus(),
        manifest_builder=build_manifest, type_registry=REGISTRY,
        agent_type="character_designer", focused_node_id="CHR",
    )
    tools.pending_patches.append({"node_id": "CHR",
        "patch": [{"op": "replace", "path": "/data/role", "value": "protagonist"}],
        "reasoning": "t"})
    tools.pending_patches.append({"node_id": "LCK",
        "patch": [{"op": "replace", "path": "/data/role", "value": "background"}],
        "reasoning": "t"})
    res = tools.commit_pending()
    assert res[0]["status"] == "committed" and res[0]["new_rev"] == 1, res
    assert res[1].get("http_status") == 403, res
    assert be.repo.load("CHR")["data"]["role"] == "protagonist"
    assert be.repo.load("LCK")["data"]["role"] == "background"
    assert tools.pending_patches == []
    assert len(tools.events.get_events(event_type="node.patched")) == 1


def scenario_mark_node_uses_pipeline(be):
    """ScopedChatTools.mark_node routes through change_status (state machine enforced)."""
    from core.chat.tools import ScopedChatTools
    from core.engine.impact import ImpactAnalyzer
    seed_graph(be.repo)
    tools = ScopedChatTools(
        repo=be.repo, patch_engine=PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS),
        rbac=RBAC(REGISTRY), locking=LockingEngine(),
        impact_analyzer=ImpactAnalyzer(be.repo.scan_all()), event_bus=EventBus(),
        manifest_builder=build_manifest, type_registry=REGISTRY,
        agent_type="user", focused_node_id="CHR",
    )
    assert "error" in tools.mark_node("CHR", "approved")  # draft -> approved is illegal
    assert "error" not in tools.mark_node("CHR", "in_review")
    assert be.repo.load("CHR")["state"]["status"] == "in_review"
    assert be.repo.load("CHR")["rev"] == 1


def scenario_no_direct_writes_outside_pipeline(be):
    """Architecture guard: chat/api/llm code never calls repo.save directly.
    Only the commit pipeline and the store layer may persist."""
    import re
    offenders = []
    for sub in ("core/chat", "core/api", "core/llm"):
        for py in (BACKEND / sub).rglob("*.py"):
            for i, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"\.save\(", line) and not line.strip().startswith("#"):
                    offenders.append(f"{py.relative_to(BACKEND)}:{i}: {line.strip()}")
    assert not offenders, "direct writes outside pipeline:\n" + "\n".join(offenders)


# ---------------------------------------------------------------- API (HTTP)

def test_api_status_codes():
    """HTTP contract: 409 on rev conflict, 403 on locked, 400 on forbidden path."""
    from fastapi.testclient import TestClient
    from core.api.app import create_app
    from core.api.dependencies import AppContext

    tmp = tempfile.mkdtemp()
    try:
        repo = FileRepository(tmp)
        seed_graph(repo)
        ctx = AppContext(tmp, backend="file")
        client = TestClient(create_app(ctx=ctx))

        r = client.post("/api/nodes/CHR/patch", json={
            "patch": [{"op": "replace", "path": "/data/role", "value": "supporting"}],
            "agent_type": "character_designer", "expected_rev": 0})
        assert r.status_code == 200, (r.status_code, r.text)
        assert r.json()["new_rev"] == 1

        r = client.post("/api/nodes/CHR/patch", json={
            "patch": [{"op": "replace", "path": "/data/role", "value": "ensemble"}],
            "agent_type": "character_designer", "expected_rev": 0})
        assert r.status_code == 409, (r.status_code, r.text)

        r = client.post("/api/nodes/LCK/patch", json={
            "patch": [{"op": "replace", "path": "/data/role", "value": "ensemble"}],
            "agent_type": "character_designer", "expected_rev": 0})
        assert r.status_code == 403, (r.status_code, r.text)

        r = client.post("/api/nodes/CHR/patch", json={
            "patch": [{"op": "replace", "path": "/data/shot_size", "value": "CU"}],
            "agent_type": "character_designer", "expected_rev": 1})
        assert r.status_code == 400, (r.status_code, r.text)

        r = client.post("/api/nodes/NOPE/patch", json={
            "patch": [], "agent_type": "character_designer"})
        assert r.status_code == 404, (r.status_code, r.text)
        print("  ✅ api status codes (200/409/403/400/404)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- runner

SCENARIOS = [
    ("forbidden path rejected", scenario_forbidden_path),
    ("rev conflict returns 409", scenario_rev_conflict),
    ("locked node rejected", scenario_locked_node),
    ("id mutation rejected", scenario_id_mutation),
    ("graph validation (dangling link)", scenario_graph_validation),
    ("manifest byte-identical on rebuild", scenario_manifest_byte_identical),
    ("stale cascade correct", scenario_stale_cascade),
    ("event emitted on commit", scenario_event_emitted),
    ("atomic failure leaves no partial write", scenario_atomic_failure_no_partial_write),
    ("status lifecycle via pipeline", scenario_status_lifecycle),
    ("chat commit_pending uses pipeline", scenario_chat_tools_use_pipeline),
    ("mark_node uses pipeline", scenario_mark_node_uses_pipeline),
]

# Architecture guards run once (not per backend)
GUARDS = [
    ("no direct writes outside pipeline", scenario_no_direct_writes_outside_pipeline),
]


def test_t2_engine():
    """pytest entry point."""
    for name, fn in SCENARIOS:
        run_for_each_backend(name, fn)
    for name, fn in GUARDS:
        fn(None)


if __name__ == "__main__":
    print("=" * 50)
    print("T2 — Core Engine acceptance tests")
    print("=" * 50)
    failed = []
    for name, fn in SCENARIOS:
        try:
            run_for_each_backend(name, fn)
        except Exception as e:  # noqa: BLE001
            failed.append((name, e))
            print(f"  ❌ {name}: {e.__class__.__name__}: {e}")
    for name, fn in GUARDS:
        try:
            fn(None)
            print(f"  ✅ {name}")
        except Exception as e:  # noqa: BLE001
            failed.append((name, e))
            print(f"  ❌ {name}: {e}")
    try:
        test_api_status_codes()
    except Exception as e:  # noqa: BLE001
        failed.append(("api status codes", e))
        print(f"  ❌ api status codes: {e.__class__.__name__}: {e}")
    print("=" * 50)
    total = len(SCENARIOS) + len(GUARDS) + 1
    print(f"Scenarios: {total - len(failed)} passed, {len(failed)} failed, {total} total")
    if failed:
        sys.exit(1)
    print("✅ ALL T2 TESTS GREEN")
