"""
T3 Layer 1 — deterministic gating tests for breakdown_graph.

Inputs : sample_project/scenario.md + creative_brief.md (+ two edited variants)
LLM    : RecordedExtractor over sample_project/fixtures/llm_recordings (no network)
Clock  : fixed (T0 for the first build, T1 for the update)
Ids    : from the breakdown keymap (deterministic)
Backends: file and postgres. Both run the same scenarios.

Run from backend/:  python3 tests/test_t3_breakdown.py
"""

import json
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from core.store.file_repository import FileRepository            # noqa: E402
from core.store.postgres_repository import PostgresRepository    # noqa: E402
from core.store.canonical import export_canonical, canonical_bytes  # noqa: E402
from core.engine.impact import ImpactAnalyzer                     # noqa: E402
from core.engine.manifest import rebuild_manifest, manifest_bytes, build_manifest  # noqa: E402
from core.engine.commit_pipeline import CommitError               # noqa: E402
from core.graphs.extractors import RecordedExtractor              # noqa: E402
from core.graphs.breakdown import (                               # noqa: E402
    make_pipeline, propose_breakdown, accept_breakdown, reject_breakdown, run_breakdown,
    check_graph, orphan_ref_count, SYSTEM_FIELDS, PENDING_META, build_breakdown_graph,
)

SAMPLE = BACKEND.parent / "sample_project"
REC = SAMPLE / "fixtures" / "llm_recordings"
BRIEF = (SAMPLE / "creative_brief.md").read_text(encoding="utf-8")
SCENARIO = (SAMPLE / "scenario.md").read_text(encoding="utf-8")
SCENARIO_DLG = (SAMPLE / "fixtures" / "scenario_update_dialogue.md").read_text(encoding="utf-8")
SCENARIO_CHR = (SAMPLE / "fixtures" / "scenario_update_character.md").read_text(encoding="utf-8")

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-02T00:00:00+00:00"
BASE_NODE_COUNT = 29
NIMA = "CHR_01"
DIALOGUE_SHOT = "SC01_SH02"
# Shots that link to NIMA via `features` (derived from the fixture, not from the code).
NIMA_DEPENDENT_SHOTS = {"SC01_SH01", "SC01_SH02", "SC02_SH01", "SC02_SH03"}
# Visual fields: must be explicit (with grounding) or tagged inferred/ambiguous.
VISUAL_FIELDS = {
    "shot_size", "angle", "lens", "movement", "first_frame_composition", "music_cue",
    "anatomy_proportions", "face_dna", "hair_dna", "default_atmosphere", "spatial_layout",
    "architecture_era", "scale_reference", "hero_elements", "dimensions", "season", "signature_marks",
}


# ============================================================ harness

class Ctx:
    """One repository + one mutable clock. Postgres runs are isolated by project_id."""

    def __init__(self, backend: str):
        self.backend = backend
        self.clock_value = T0
        self.pid = f"t3-{uuid.uuid4().hex[:8]}"
        self._tmp = None
        clock = lambda: self.clock_value  # noqa: E731
        if backend == "file":
            self._tmp = tempfile.mkdtemp(prefix="t3_")
            self.repo = FileRepository(self._tmp, clock=clock)
        elif backend == "postgres":
            self.repo = PostgresRepository(project_id=self.pid, clock=clock)
        else:
            raise ValueError(backend)
        self.pipe = make_pipeline(self.repo, self.pid)
        self.extractor = RecordedExtractor(REC)

    def close(self):
        self.repo.purge()
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)

    def breakdown(self, scenario_text: str):
        propose_breakdown(self.pipe, self.repo, self.extractor, scenario_text, BRIEF)
        return accept_breakdown(self.pipe, self.repo)

    def nodes(self) -> dict:
        return {n["id"]: n for n in self.repo.scan_all()}


def build_base(backend: str) -> Ctx:
    ctx = Ctx(backend)
    ctx.breakdown(SCENARIO)
    return ctx


def diff_fields(a: dict, b: dict, prefix="") -> set:
    """Set of dotted paths whose values differ between two node dicts."""
    out = set()
    keys = set(a) | set(b)
    for k in keys:
        pa, pb = f"{prefix}{k}", f"{prefix}{k}"
        va, vb = a.get(k, "<absent>"), b.get(k, "<absent>")
        if isinstance(va, dict) and isinstance(vb, dict):
            out |= diff_fields(va, vb, prefix=f"{pa}.")
        elif va != vb:
            out.add(pa)
    return out


def snapshot(ctx: Ctx) -> dict:
    return export_canonical(ctx.repo)


def assert_eq(a, b, msg):
    if a != b:
        raise AssertionError(f"{msg}: expected {b!r}, got {a!r}")


# ============================================================ tests

def test_sample_script_builds_clean_graph(backend):
    ctx = Ctx(backend)
    try:
        res = ctx.breakdown(SCENARIO)
        assert_eq(len(res["created"]), BASE_NODE_COUNT, "created nodes")
        nodes = list(ctx.nodes().values())
        assert_eq(check_graph(nodes), [], "validator errors")
        assert_eq(orphan_ref_count(nodes), 0, "orphan references")
        # the CLI validator must agree (writes canonical node files to a temp dir)
        out = Path(tempfile.mkdtemp(prefix="t3cli_"))
        try:
            for n in nodes:
                (out / f"{n['id']}.node.json").write_bytes(canonical_bytes(n))
            proc = subprocess.run([sys.executable, str(BACKEND / "scripts" / "validate_graph.py"), str(out)],
                                  capture_output=True, text=True, timeout=120)
            assert_eq(proc.returncode, 0, f"validate_graph.py exit (stderr: {proc.stderr[-300:]})")
        finally:
            shutil.rmtree(out, ignore_errors=True)
        assert_eq(ctx.repo.load_meta(PENDING_META)["status"], "applied", "pending status")
    finally:
        ctx.close()


def test_inferred_and_ambiguous_tagging(backend):
    ctx = build_base(backend)
    try:
        nodes = ctx.nodes()
        # 1) every provenance path points at a field that exists in data
        for n in nodes.values():
            for path in n["provenance"]:
                assert path.startswith("data."), f"{n['id']}: provenance path {path}"
                field = path[len("data."):]
                assert field in n["data"], f"{n['id']}: provenance '{path}' has no data field"
        # 2) explicit <=> grounded (the builder records grounding per field)
        built = run_breakdown(RecordedExtractor(REC), SCENARIO, BRIEF, {}, T0)["built"]
        grounded = {(g["node"], g["field"]) for g in built["grounding"] if g["status"] == "grounded"}
        explicit = set()
        for n in nodes.values():
            for path, tag in n["provenance"].items():
                if tag == "explicit" and path[len("data."):] not in SYSTEM_FIELDS:
                    explicit.add((n["id"], path[len("data."):]))
        assert_eq(explicit, grounded, "explicit provenance must equal grounded fields")
        # 3) every visual field not explicit is inferred or ambiguous
        checked = 0
        for n in nodes.values():
            for field in n["data"]:
                if field not in VISUAL_FIELDS:
                    continue
                checked += 1
                tag = n["provenance"][f"data.{field}"]
                if (n["id"], field) in grounded:
                    assert tag == "explicit", f"{n['id']}.{field} grounded but tagged {tag}"
                else:
                    assert tag in ("inferred", "ambiguous"), f"{n['id']}.{field} tagged {tag}"
        assert checked > 0, "no visual fields checked"
        # 4) sanity: both tags actually occur, and the known inferred lens is inferred
        tags = {t for n in nodes.values() for t in n["provenance"].values()}
        assert {"explicit", "inferred"} <= tags, f"tags seen: {tags}"
        assert_eq(nodes["SC01_SH01"]["provenance"]["data.lens"], "inferred", "lens tag")
        assert_eq(nodes["SC01_SH02"]["provenance"]["data.dialogue"], "explicit", "dialogue tag")
    finally:
        ctx.close()


def test_determinism_two_runs_byte_identical(backend):
    a, b = build_base(backend), build_base(backend)
    try:
        sa, sb = snapshot(a), snapshot(b)
        assert_eq(set(sa), set(sb), "node id sets")
        diffs = [k for k in sa if sa[k] != sb[k]]
        assert_eq(diffs, [], "nodes that differ between two runs")
        assert all(b'"updated_at": "2026-01-01T00:00:00+00:00"' in v for v in sa.values()), \
            "meta.updated_at must come from the fixed clock"
        # project_id is an input to the manifest; compare with the same id on both sides
        na, nb = sorted(a.repo.scan_all(), key=lambda n: n["id"]), sorted(b.repo.scan_all(), key=lambda n: n["id"])
        ma = manifest_bytes(build_manifest(na, project_id="T3-DET"))
        mb = manifest_bytes(build_manifest(nb, project_id="T3-DET"))
        assert_eq(ma, mb, "manifest bytes across runs")
        # the repository rebuild is byte-identical on repeat (input order does not matter)
        r1 = manifest_bytes(rebuild_manifest(a.repo, a.pid))
        r2 = manifest_bytes(rebuild_manifest(a.repo, a.pid))
        assert_eq(r1, r2, "manifest rebuild from the same nodes")
    finally:
        a.close()
        b.close()


def test_no_op_second_run(backend):
    ctx = build_base(backend)
    try:
        before = snapshot(ctx)
        ctx.clock_value = T1
        propose_breakdown(ctx.pipe, ctx.repo, ctx.extractor, SCENARIO, BRIEF)
        pending = ctx.repo.load_meta(PENDING_META)
        assert_eq((len(pending["creates"]), len(pending["changes"])), (0, 0), "same input must be a no-op")
        res = accept_breakdown(ctx.pipe, ctx.repo)
        assert_eq((res["created"], res["changed"], res["stale_propagated"]), ([], [], []), "no-op commit")
        assert_eq(snapshot(ctx), before, "nodes after no-op")
    finally:
        ctx.close()


def test_update_dialogue_changes_exactly_one_shot(backend):
    ctx = build_base(backend)
    try:
        before = snapshot(ctx)
        nodes_before = list(ctx.nodes().values())
        ctx.clock_value = T1

        # propose must not write nodes
        propose_breakdown(ctx.pipe, ctx.repo, ctx.extractor, SCENARIO_DLG, BRIEF)
        assert_eq(snapshot(ctx), before, "propose must not write any node")
        pending = ctx.repo.load_meta(PENDING_META)
        assert_eq([c["node_id"] for c in pending["changes"]], [DIALOGUE_SHOT], "pending change set")

        res = accept_breakdown(ctx.pipe, ctx.repo)
        after = snapshot(ctx)
        after_nodes = {n["id"]: n for n in ctx.repo.scan_all()}

        # 1) exactly one shot changed content, rev +1, updated_at from fixed clock
        changed = [nid for nid in before if before[nid] != after.get(nid)]
        assert_eq(changed, [DIALOGUE_SHOT], "nodes whose canonical bytes changed")
        node = after_nodes[DIALOGUE_SHOT]
        assert_eq(node["rev"], 1, "changed shot rev")
        assert_eq(node["meta"]["updated_at"], T1, "changed shot updated_at")
        assert_eq(node["data"]["dialogue"][0]["text"], "امشب هم باران تمام نخواهد شد.", "new dialogue text")

        # 3) impact set = exactly what the analyzer returns; for a shot it is empty
        impact = ImpactAnalyzer(nodes_before).find_impacted(DIALOGUE_SHOT)["transitive"]
        assert_eq(impact, [], "impact analyzer set for a shot")
        assert_eq(res["stale_propagated"], [], "stale set for dialogue change")

        # 2) every node outside the impact set is canonically identical (incl. state)
        for nid in before:
            if nid != DIALOGUE_SHOT:
                assert_eq(after[nid], before[nid], f"{nid} must be untouched")

        # 4) locked/approved untouched: none locked in this fixture
        assert_eq([n["id"] for n in after_nodes.values() if n["state"]["locked"]], [], "locked nodes")

        # 5) existing ids unchanged
        assert_eq(set(after), set(before), "id set")
        assert_eq(check_graph(list(after_nodes.values())), [], "validator after update")
    finally:
        ctx.close()


def test_update_character_stale_set_is_exact(backend):
    ctx = build_base(backend)
    try:
        before = snapshot(ctx)
        nodes_before = list(ctx.nodes().values())
        ctx.clock_value = T1
        propose_breakdown(ctx.pipe, ctx.repo, ctx.extractor, SCENARIO_CHR, BRIEF)
        res = accept_breakdown(ctx.pipe, ctx.repo)
        after = snapshot(ctx)
        after_nodes = {n["id"]: n for n in ctx.repo.scan_all()}

        # the analyzer's answer is the reference; it must equal the hand-derived set
        analyzer_set = set(ImpactAnalyzer(nodes_before).find_impacted(NIMA)["transitive"])
        assert_eq(analyzer_set, NIMA_DEPENDENT_SHOTS, "analyzer impact set for character")
        assert_eq(set(res["stale_propagated"]), NIMA_DEPENDENT_SHOTS, "stale set written")

        # changed node: content change, rev +1, updated_at from fixed clock
        assert_eq(after_nodes[NIMA]["rev"], 1, "character rev")
        assert_eq(after_nodes[NIMA]["meta"]["updated_at"], T1, "character updated_at")
        assert_eq(after_nodes[NIMA]["data"]["signature_marks"], "کت سرمه‌ای کهنه‌ای", "character content")

        # impact nodes: only state.stale/stale_reason differ; rev and updated_at unchanged
        for nid in NIMA_DEPENDENT_SHOTS:
            b, a = nodes_before_map(nodes_before)[nid], after_nodes[nid]
            assert_eq(a["state"]["stale"], True, f"{nid} stale flag")
            assert (a["state"]["stale_reason"] or "").startswith("Upstream change in"), f"{nid} reason"
            assert_eq(a["rev"], b["rev"], f"{nid} rev (flag-only)")
            assert_eq(a["meta"]["updated_at"], b["meta"]["updated_at"], f"{nid} updated_at (flag-only)")
            d = diff_fields(b, a)
            assert_eq(d, {"state.stale", "state.stale_reason"}, f"{nid} differing fields")

        # every other node is canonically identical (incl. state)
        for nid in before:
            if nid != NIMA and nid not in NIMA_DEPENDENT_SHOTS:
                assert_eq(after[nid], before[nid], f"{nid} must be untouched")

        # ids unchanged
        assert_eq(set(after), set(before), "id set")
    finally:
        ctx.close()


def nodes_before_map(nodes_list):
    return {n["id"]: n for n in nodes_list}


def test_locked_target_gets_conflict_not_write(backend):
    ctx = build_base(backend)
    try:
        ctx.pipe.change_status(NIMA, "in_review", agent_type="user")
        ctx.pipe.change_status(NIMA, "approved", agent_type="user")
        assert_eq(ctx.repo.load(NIMA)["state"]["locked"], True, "approved node must be locked")
        before = snapshot(ctx)
        ctx.clock_value = T1
        propose_breakdown(ctx.pipe, ctx.repo, ctx.extractor, SCENARIO_CHR, BRIEF)
        res = accept_breakdown(ctx.pipe, ctx.repo)
        after = snapshot(ctx)
        assert_eq(after, before, "nothing may be written when the target is locked")
        reasons = [(c["node_id"], c["reason"]) for c in res["conflicts"]]
        assert_eq(reasons, [(NIMA, "locked_target")], "conflict items")
        assert_eq(res["changed"], [], "changed list")
    finally:
        ctx.close()


def test_locked_dependent_gets_conflict_not_stale(backend):
    ctx = build_base(backend)
    try:
        ctx.pipe.change_status(DIALOGUE_SHOT, "in_review", agent_type="user")
        ctx.pipe.change_status(DIALOGUE_SHOT, "approved", agent_type="user")
        before = snapshot(ctx)
        nodes_before = list(ctx.nodes().values())
        ctx.clock_value = T1
        propose_breakdown(ctx.pipe, ctx.repo, ctx.extractor, SCENARIO_CHR, BRIEF)
        res = accept_breakdown(ctx.pipe, ctx.repo)
        after = snapshot(ctx)
        after_nodes = {n["id"]: n for n in ctx.repo.scan_all()}

        assert_eq(after[DIALOGUE_SHOT], before[DIALOGUE_SHOT], "locked dependent must be untouched")
        locked_conf = [c for c in res["conflicts"] if c["reason"] == "locked_dependent"]
        assert_eq([c["node_id"] for c in locked_conf], [DIALOGUE_SHOT], "locked_dependent conflict")
        expected_stale = NIMA_DEPENDENT_SHOTS - {DIALOGUE_SHOT}
        assert_eq(set(res["stale_propagated"]), expected_stale, "stale set excludes locked node")
        assert_eq(after_nodes[NIMA]["rev"], 1, "character still applied")
        for nid in expected_stale:
            assert_eq(diff_fields(nodes_before_map(nodes_before)[nid], after_nodes[nid]),
                      {"state.stale", "state.stale_reason"}, f"{nid} flag-only")
    finally:
        ctx.close()


def test_stale_rev_mismatch_is_409_and_writes_nothing(backend):
    ctx = build_base(backend)
    try:
        ctx.clock_value = T1
        propose_breakdown(ctx.pipe, ctx.repo, ctx.extractor, SCENARIO_DLG, BRIEF)
        # someone else commits to the same shot after the proposal was made
        ctx.pipe.commit_batch(actor="user", changes=[{
            "node_id": DIALOGUE_SHOT, "base_rev": 0,
            "patch": [{"op": "replace", "path": "/title", "value": "عنوان تغییر کرده"}]}],
            reasoning="concurrent edit")
        before = snapshot(ctx)
        try:
            accept_breakdown(ctx.pipe, ctx.repo)
            raise AssertionError("accept must fail with 409")
        except CommitError as e:
            assert_eq(e.status_code, 409, "status code")
        assert_eq(snapshot(ctx), before, "a conflicted accept writes nothing")
        assert_eq(ctx.repo.load_meta(PENDING_META)["status"], "pending", "pending stays pending")
    finally:
        ctx.close()


def test_reject_writes_nothing(backend):
    ctx = build_base(backend)
    try:
        before = snapshot(ctx)
        ctx.clock_value = T1
        propose_breakdown(ctx.pipe, ctx.repo, ctx.extractor, SCENARIO_DLG, BRIEF)
        reject_breakdown(ctx.pipe, ctx.repo)
        assert_eq(snapshot(ctx), before, "reject must not write nodes")
        assert_eq(ctx.repo.load_meta(PENDING_META)["status"], "rejected", "status")
    finally:
        ctx.close()


def test_per_type_data_validation_is_enforced(backend):
    ctx = build_base(backend)
    try:
        assert "character" in ctx.pipe.patch_engine.type_schemas, "per-type schemas keyed by type"
        before = snapshot(ctx)
        try:
            ctx.pipe.commit(NIMA, [{"op": "replace", "path": "/data/role", "value": "a"}],
                            agent_type="user")
            raise AssertionError("invalid enum must be rejected")
        except CommitError as e:
            assert_eq(e.status_code, 400, "invalid per-type data status")
        assert_eq(snapshot(ctx), before, "rejected commit writes nothing")
    finally:
        ctx.close()


def test_breakdown_is_a_langgraph_and_agents_do_not_write(backend):
    graph = build_breakdown_graph(RecordedExtractor(REC))
    assert hasattr(graph, "invoke"), "breakdown must compile to a LangGraph"
    src = (BACKEND / "core" / "graphs" / "breakdown.py").read_text(encoding="utf-8")
    assert ".save(" not in src and "save_many(" not in src, "breakdown must not write storage directly"


def test_appcontext_defaults_to_postgres(backend):
    from core.api.dependencies import AppContext
    from core.store.postgres_repository import PostgresRepository
    tmp = Path(tempfile.mkdtemp(prefix="t3ctx_")) / f"proj-{uuid.uuid4().hex[:6]}"
    ctx = AppContext(str(tmp))
    try:
        assert_eq(ctx.backend, "postgres", "AppContext default backend")
        assert isinstance(ctx.repo, PostgresRepository), type(ctx.repo)
        assert_eq(ctx.repo.project_id, tmp.name, "project_id is the project directory name")
    finally:
        ctx.repo.purge()
        shutil.rmtree(tmp.parent, ignore_errors=True)


def test_sample_loads_through_app_and_is_removable(backend):
    """The sample is an ordinary project loaded through the app's own pipeline; purge removes it."""
    from core.api.dependencies import AppContext
    tmp = Path(tempfile.mkdtemp(prefix="t3sample_")) / "sample"
    ctx = AppContext(str(tmp), backend=backend)
    try:
        propose_breakdown(ctx.commit_pipeline, ctx.repo, RecordedExtractor(REC), SCENARIO, BRIEF)
        accept_breakdown(ctx.commit_pipeline, ctx.repo)
        assert_eq(len(ctx.repo.scan_all()), BASE_NODE_COUNT, "sample loaded")
        ctx.repo.purge()
        assert_eq(ctx.repo.scan_all(), [], "nodes after purge")
        assert_eq(ctx.repo.load_meta(PENDING_META), None, "pending meta after purge")
        assert_eq(ctx.repo.load_manifest(), None, "manifest after purge")
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)


def test_production_requires_database_url(backend):
    """HADDI_ENV=production must refuse the dev DSN; an explicit HADDI_DATABASE_URL is used as-is."""
    import os
    from core.store.postgres_repository import resolve_dsn, DEFAULT_DSN
    saved = {k: os.environ.get(k) for k in ("HADDI_ENV", "HADDI_DATABASE_URL")}
    try:
        os.environ.pop("HADDI_DATABASE_URL", None)
        os.environ["HADDI_ENV"] = "production"
        try:
            resolve_dsn()
            raise AssertionError("production without HADDI_DATABASE_URL must fail")
        except RuntimeError:
            pass
        os.environ["HADDI_DATABASE_URL"] = "postgresql://u:p@db.example:5432/haddi"
        assert_eq(resolve_dsn(), "postgresql://u:p@db.example:5432/haddi", "production DSN from env")
        os.environ["HADDI_ENV"] = "development"
        os.environ.pop("HADDI_DATABASE_URL", None)
        assert_eq(resolve_dsn(), DEFAULT_DSN, "development keeps the dev default")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


SCENARIOS = [
    test_sample_script_builds_clean_graph,
    test_inferred_and_ambiguous_tagging,
    test_determinism_two_runs_byte_identical,
    test_no_op_second_run,
    test_update_dialogue_changes_exactly_one_shot,
    test_update_character_stale_set_is_exact,
    test_locked_target_gets_conflict_not_write,
    test_locked_dependent_gets_conflict_not_stale,
    test_stale_rev_mismatch_is_409_and_writes_nothing,
    test_reject_writes_nothing,
    test_per_type_data_validation_is_enforced,
    test_breakdown_is_a_langgraph_and_agents_do_not_write,
    test_appcontext_defaults_to_postgres,
    test_sample_loads_through_app_and_is_removable,
    test_production_requires_database_url,
]


def main():
    total_pass = total_fail = 0
    for backend in ("file", "postgres"):
        print(f"\n== backend: {backend} ==")
        passed = failed = 0
        for fn in SCENARIOS:
            try:
                if fn.__code__.co_argcount == 1:
                    fn(backend)
                else:
                    fn()
                passed += 1
                print(f"  ✅ {fn.__name__}")
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"  ❌ {fn.__name__}: {type(e).__name__}: {e}")
        print(f"Scenarios [{backend}]: {passed} passed, {failed} failed, {passed + failed} total")
        total_pass += passed
        total_fail += failed
    print(f"\nResults: {total_pass} passed, {total_fail} failed, {total_pass + total_fail} total")
    return 0 if total_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
