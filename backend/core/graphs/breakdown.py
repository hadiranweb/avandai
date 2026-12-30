"""
breakdown.py — T3 breakdown graph (LangGraph).

Flow:  extract  ->  build  ->  check
  extract : extractor.extract(scenario, brief)          (LLM or recording)
  build   : deterministic. Ids, parents/children, links, provenance, grounding.
  check   : registry, envelope, data schema, provenance, referential integrity,
            parent/child symmetry, provenance coverage.

Agent output is a PENDING record only (meta document). No node is written
until accept_breakdown() runs commit_batch as actor 'user'. Re-running on an
edited script proposes content changes as patches with base_rev.

Ids are stable across runs: a keymap (meta 'breakdown_keymap') maps
"<kind>:<key>" to the id assigned the first time, so an LLM that reorders
entities does not renumber the graph.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import re
from pathlib import Path
from typing import TypedDict

import jsonpatch
from langgraph.graph import StateGraph, END

from ..engine.patch_engine import PatchEngine
from ..engine.rbac import RBAC
from ..engine.locking import LockingEngine
from ..engine.events import EventBus
from ..engine.commit_pipeline import CommitPipeline, CommitError
from .extractors import input_sha

BACKEND = Path(__file__).resolve().parents[2]
ASSETS = BACKEND / "assets"
REGISTRY = json.loads((ASSETS / "type_registry.json").read_text(encoding="utf-8"))
ENVELOPE = json.loads((ASSETS / "schemas" / "envelope.schema.json").read_text(encoding="utf-8"))
TYPE_SCHEMAS = {
    p.name[: -len(".schema.json")]: json.loads(p.read_text(encoding="utf-8"))
    for p in (ASSETS / "schemas").glob("*.schema.json")
    if p.name != "envelope.schema.json"
}

AGENT = "agent:breakdown"
KEYMAP_META = "breakdown_keymap"
PENDING_META = "breakdown_pending"
SOURCE_FILES = ("scenario.md", "creative_brief.md")
CONTENT_FIELDS = ("data", "title", "summary", "links", "children", "parent", "provenance")
# Structural fields set by the builder itself (not model-inferred).
SYSTEM_FIELDS = frozenset({"order", "kind", "uri"})
PROVENANCE_VALUES = frozenset({"explicit", "inferred", "ambiguous"})

FIXED = {
    "project": "PRJ_01",
    "cat_characters": "CAT_CHARACTERS",
    "cat_environments": "CAT_ENVIRONMENTS",
    "cat_props": "CAT_PROPS",
    "cat_shots": "CAT_SHOTS",
    "cat_inputs": "CAT_INPUTS",
    "doc_scenario": "DOC_SCENARIO",
    "doc_brief": "DOC_BRIEF",
}


class BreakdownError(Exception):
    pass


def make_pipeline(repo, project_id: str = "") -> CommitPipeline:
    return CommitPipeline(
        repo=repo,
        patch_engine=PatchEngine(REGISTRY, ENVELOPE, TYPE_SCHEMAS),
        rbac=RBAC(REGISTRY),
        locking=LockingEngine(),
        events=EventBus(),
        project_id=project_id,
    )


def _validator():
    spec = importlib.util.spec_from_file_location(
        "validate_graph", BACKEND / "scripts" / "validate_graph.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ============================================================ id allocation

class IdAllocator:
    """Stable ids. Known tokens reuse their id; new tokens take the lowest free number."""

    def __init__(self, keymap: dict):
        self.keymap = dict(keymap)

    def alloc(self, token: str, make_id) -> str:
        if token in self.keymap:
            return self.keymap[token]
        used = set(self.keymap.values())
        n = 1
        while make_id(n) in used:
            n += 1
        new_id = make_id(n)
        self.keymap[token] = new_id
        return new_id


# ============================================================ grounding helpers

def _find_quote(quote: str, sources: dict):
    if "\n" in quote:
        return None
    for name in SOURCE_FILES:
        text = sources.get(name, "")
        if quote and quote in text:
            return name, text
    return None


def _line_ref(name: str, text: str, quote: str) -> str:
    line = text.count("\n", 0, text.index(quote)) + 1
    return f"{name}#L{line}-L{line}"


# ============================================================ deterministic build

def build_candidates(extraction: dict, sources: dict, keymap: dict, ts: str) -> dict:
    """Turn a structured extraction into full node documents.

    Returns {"nodes": [...], "keymap": {...}, "grounding": [...], "warnings": [...]}.
    """
    ids = IdAllocator(keymap)
    out: dict = {}
    order: list = []
    grounding: list = []
    warnings: list = []
    lookup: dict = {}          # entity key -> (kind, id)
    children: dict = {}        # parent id -> [child ids]

    def assemble(nid, typ, title, summary, parent, data, evidence, ambiguous,
                 links=None, extra_refs=()):
        data = copy.deepcopy(data or {})
        evidence = evidence or {}
        ambiguous = set(ambiguous or [])
        prov: dict = {}
        refs = set(extra_refs)
        for field in data:
            path = f"data.{field}"
            if field in SYSTEM_FIELDS:
                prov[path] = "explicit"
                continue
            quote = evidence.get(field)
            if quote:
                found = _find_quote(quote, sources)
                if found:
                    prov[path] = "explicit"
                    refs.add(_line_ref(found[0], found[1], quote))
                    grounding.append({"node": nid, "field": field, "status": "grounded"})
                else:
                    prov[path] = "ambiguous"
                    grounding.append({"node": nid, "field": field, "status": "ungrounded"})
                    warnings.append(f"{nid}.{field}: evidence not found in sources; tagged ambiguous")
            elif field in ambiguous:
                prov[path] = "ambiguous"
            else:
                prov[path] = "inferred"
        for f in evidence:
            if f not in data:
                warnings.append(f"{nid}: evidence given for unknown field '{f}', ignored")
        node = {
            "id": nid,
            "type": typ,
            "schema": REGISTRY["types"][typ]["schema"],
            "rev": 0,
            "title": (title or nid)[:200],
            "summary": (summary or "")[:300],
            "parent": parent,
            "children": [],
            "links": list(links or []),
            "data": data,
            "provenance": prov,
            "state": {"status": "draft", "locked": False, "stale": False, "stale_reason": None},
            "meta": {"created_at": ts, "updated_at": ts, "created_by": AGENT,
                     "updated_by": AGENT, "source_refs": sorted(refs)},
        }
        out[nid] = node
        order.append(nid)
        if parent:
            children.setdefault(parent, []).append(nid)
        return node

    def register(kind_key_list, kind):
        for ent in kind_key_list:
            key = ent.get("key")
            if not key or not re.fullmatch(r"[a-z0-9_]+", key):
                raise BreakdownError(f"{kind}: invalid key {key!r}")
            if key in lookup:
                raise BreakdownError(f"duplicate entity key {key!r}")
            lookup[key] = (kind, None)

    project = extraction.get("project") or {}
    characters = extraction.get("characters") or []
    environments = extraction.get("environments") or []
    props = extraction.get("props") or []
    scenes = extraction.get("scenes") or []
    shots = extraction.get("shots") or []
    beats = extraction.get("beats") or []
    register(characters, "character")
    register(environments, "environment")
    register(props, "prop")
    register(scenes, "scene")
    register(shots, "shot")
    register(beats, "beat")

    # ---- fixed structure -------------------------------------------------
    cat_defs = [
        ("cat_characters", "شخصیت‌ها"),
        ("cat_environments", "محیط‌ها"),
        ("cat_props", "اشیا"),
        ("cat_shots", "سکانس‌ها و شات‌ها"),
        ("cat_inputs", "ورودی‌ها"),
    ]
    cat_ids = [FIXED[k] for k, _ in cat_defs]
    assemble(FIXED["project"], "project", project.get("title") or "پروژه", project.get("summary"),
             None, project.get("data"), project.get("evidence"), project.get("ambiguous"))
    for key, title in cat_defs:
        assemble(FIXED[key], "category", title, "", FIXED["project"], {}, {}, [])
    assemble(FIXED["doc_scenario"], "input_doc", "صحنه‌نامه", "متن صحنه‌نامه",
             FIXED["cat_inputs"], {"kind": "scenario", "uri": "scenario.md"}, {}, [],
             extra_refs={"scenario.md"})
    assemble(FIXED["doc_brief"], "input_doc", "بریف خلاقانه", "بریف خلاقانه",
             FIXED["cat_inputs"], {"kind": "brief", "uri": "creative_brief.md"}, {}, [],
             extra_refs={"creative_brief.md"})

    # ---- entities --------------------------------------------------------
    for ent in characters:
        cid = ids.alloc(f"character:{ent['key']}", lambda n: f"CHR_{n:02d}")
        lookup[ent["key"]] = ("character", cid)
        assemble(cid, "character", ent.get("title"), ent.get("summary"), FIXED["cat_characters"],
                 ent.get("data"), ent.get("evidence"), ent.get("ambiguous"))

    for ent in environments:
        eid = ids.alloc(f"environment:{ent['key']}", lambda n: f"ENV_{n:02d}")
        lookup[ent["key"]] = ("environment", eid)
        assemble(eid, "environment", ent.get("title"), ent.get("summary"), FIXED["cat_environments"],
                 ent.get("data"), ent.get("evidence"), ent.get("ambiguous"))

    for ent in props:
        pid = ids.alloc(f"prop:{ent['key']}", lambda n: f"PRP_{n:02d}")
        lookup[ent["key"]] = ("prop", pid)
        assemble(pid, "prop", ent.get("title"), ent.get("summary"), FIXED["cat_props"],
                 ent.get("data"), ent.get("evidence"), ent.get("ambiguous"))

    for ent in scenes:
        sid = ids.alloc(f"scene:{ent['key']}", lambda n: f"SC{n:02d}")
        lookup[ent["key"]] = ("scene", sid)
        links = []
        if ent.get("environment"):
            env = lookup.get(ent["environment"])
            if not env or env[0] != "environment":
                raise BreakdownError(f"scene {ent['key']}: unknown environment {ent['environment']!r}")
            links.append({"rel": "located_in", "to": env[1]})
        assemble(sid, "scene", ent.get("title"), ent.get("summary"), FIXED["cat_shots"],
                 ent.get("data"), ent.get("evidence"), ent.get("ambiguous"), links=links)

    shot_counter: dict = {}
    for ent in shots:
        scene = lookup.get(ent.get("scene"))
        if not scene or scene[0] != "scene":
            raise BreakdownError(f"shot {ent['key']}: unknown scene {ent.get('scene')!r}")
        sc_id = scene[1]
        shot_id = ids.alloc(f"shot:{ent['key']}", lambda n, s=sc_id: f"{s}_SH{n:02d}")
        lookup[ent["key"]] = ("shot", shot_id)
        shot_counter[sc_id] = shot_counter.get(sc_id, 0) + 1
        data = dict(ent.get("data") or {})
        data["order"] = shot_counter[sc_id]
        links = []
        for k in ent.get("features") or []:
            target = lookup.get(k)
            if not target or target[0] not in ("character", "prop"):
                raise BreakdownError(f"shot {ent['key']}: feature {k!r} is not a character or prop")
            links.append({"rel": "features", "to": target[1]})
        if ent.get("located_in"):
            env = lookup.get(ent["located_in"])
            if not env or env[0] != "environment":
                raise BreakdownError(f"shot {ent['key']}: unknown environment {ent['located_in']!r}")
            links.append({"rel": "located_in", "to": env[1]})
        assemble(shot_id, "shot", ent.get("title"), ent.get("summary"), sc_id,
                 data, ent.get("evidence"), ent.get("ambiguous"), links=links)

    beat_counter: dict = {}
    for ent in beats:
        shot = lookup.get(ent.get("shot"))
        if not shot or shot[0] != "shot":
            raise BreakdownError(f"beat {ent['key']}: unknown shot {ent.get('shot')!r}")
        sh_id = shot[1]
        beat_id = ids.alloc(f"beat:{ent['key']}", lambda n, s=sh_id: f"{s}_B{n:02d}")
        lookup[ent["key"]] = ("beat", beat_id)
        beat_counter[sh_id] = beat_counter.get(sh_id, 0) + 1
        data = dict(ent.get("data") or {})
        data["order"] = beat_counter[sh_id]
        assemble(beat_id, "beat", ent.get("title"), ent.get("summary"), sh_id,
                 data, ent.get("evidence"), ent.get("ambiguous"))

    # ---- dialogue: speaker key -> character id, line -> text -----------------
    for nid, node in out.items():
        if "dialogue" not in node["data"]:
            continue
        resolved = []
        for d in node["data"]["dialogue"]:
            who = lookup.get(d.get("speaker"))
            if not who or who[0] != "character":
                raise BreakdownError(f"{nid}: dialogue speaker {d.get('speaker')!r} is not a character key")
            item = {"character_id": who[1], "text": d.get("line", "")}
            if d.get("delivery"):
                item["delivery"] = d["delivery"]
            resolved.append(item)
        node["data"]["dialogue"] = resolved
        # provenance for dialogue is per-field, and its evidence was already checked
        ev = node["meta"]["source_refs"]
        node["meta"]["source_refs"] = ev

    # ---- containment lists -------------------------------------------------
    children[FIXED["project"]] = list(cat_ids)
    children[FIXED["cat_inputs"]] = [FIXED["doc_scenario"], FIXED["doc_brief"]]
    for nid, kids in children.items():
        out[nid]["children"] = kids

    return {
        "nodes": [out[i] for i in order],
        "keymap": ids.keymap,
        "grounding": grounding,
        "warnings": warnings,
    }


# ============================================================ checks

def check_graph(nodes: list) -> list:
    """All validators that must pass with zero errors. Returns error strings."""
    vg = _validator()
    errors: list = []
    envelope = vg.load_envelope_schema()
    for n in nodes:
        errors += vg.validate_envelope(n, envelope)
        errors += vg.validate_data_schema(n)
        errors += vg.validate_type_registry(n, REGISTRY)
        errors += vg.validate_provenance(n)
        errors += vg.validate_state_machine(n)
        # provenance coverage: every data field is tagged, with a valid value
        for field in n.get("data", {}):
            path = f"data.{field}"
            value = n.get("provenance", {}).get(path)
            if value is None:
                errors.append(f"[{n['id']}] field '{field}' has no provenance tag")
            elif value not in PROVENANCE_VALUES:
                errors.append(f"[{n['id']}] provenance '{path}' has invalid value {value!r}")
    errors += vg.validate_graph(nodes, REGISTRY)

    by_id = {n["id"]: n for n in nodes}
    for n in nodes:
        pid = n.get("parent")
        if pid and pid in by_id and n["id"] not in by_id[pid].get("children", []):
            errors.append(f"[{n['id']}] parent '{pid}' does not list it as a child")
        for cid in n.get("children", []):
            if cid in by_id and by_id[cid].get("parent") != n["id"]:
                errors.append(f"[{cid}] listed under '{n['id']}' but its parent differs")
    return errors


def orphan_ref_count(nodes: list) -> int:
    """Number of parent/children/link references that point at a missing id."""
    ids = {n["id"] for n in nodes}
    count = 0
    for n in nodes:
        if n.get("parent") and n["parent"] not in ids:
            count += 1
        count += sum(1 for c in n.get("children", []) if c not in ids)
        count += sum(1 for l in n.get("links", []) if l.get("to") not in ids)
    return count


# ============================================================ LangGraph

class _BreakdownState(TypedDict, total=False):
    scenario_text: str
    brief_text: str
    keymap: dict
    ts: str
    extraction: dict
    built: dict
    errors: list


def build_breakdown_graph(extractor):
    def n_extract(s):
        return {"extraction": extractor.extract(s["scenario_text"], s["brief_text"])}

    def n_build(s):
        sources = {"scenario.md": s["scenario_text"], "creative_brief.md": s["brief_text"]}
        return {"built": build_candidates(s["extraction"], sources, s["keymap"], s["ts"])}

    def n_check(s):
        return {"errors": check_graph(s["built"]["nodes"])}

    g = StateGraph(_BreakdownState)
    g.add_node("extract", n_extract)
    g.add_node("build", n_build)
    g.add_node("check", n_check)
    g.set_entry_point("extract")
    g.add_edge("extract", "build")
    g.add_edge("build", "check")
    g.add_edge("check", END)
    return g.compile()


def run_breakdown(extractor, scenario_text: str, brief_text: str, keymap: dict, ts: str) -> dict:
    graph = build_breakdown_graph(extractor)
    final = graph.invoke({"scenario_text": scenario_text, "brief_text": brief_text,
                          "keymap": keymap, "ts": ts})
    return {"built": final["built"], "errors": final.get("errors", [])}


# ============================================================ propose / accept / reject

def _content(node: dict) -> dict:
    return {k: node.get(k) for k in CONTENT_FIELDS}


def _diff_patch(existing: dict, candidate: dict):
    """RFC 6902 patch from existing to candidate content. None when unchanged."""
    if _content(existing) == _content(candidate):
        return None
    old = dict(_content(existing), meta={"source_refs": existing["meta"].get("source_refs", [])})
    new = dict(_content(candidate), meta={"source_refs": candidate["meta"].get("source_refs", [])})
    return jsonpatch.make_patch(old, new).patch


def propose_breakdown(pipeline, repo, extractor, scenario_text: str, brief_text: str) -> dict:
    """Run the graph and record a PENDING batch. Writes no node."""
    ts = repo.clock()
    keymap = repo.load_meta(KEYMAP_META) or {}
    result = run_breakdown(extractor, scenario_text, brief_text, keymap, ts)
    if result["errors"]:
        raise BreakdownError(f"candidate graph failed checks: {result['errors'][:5]}")

    built = result["built"]
    creates, changes = [], []
    for node in built["nodes"]:
        existing = repo.load(node["id"])
        if existing is None:
            creates.append(node)
            continue
        patch = _diff_patch(existing, node)
        if patch:
            changes.append({"node_id": node["id"], "base_rev": existing["rev"], "patch": patch})

    pending = {
        "run_id": hashlib.sha256((input_sha(scenario_text, brief_text) + ts).encode()).hexdigest()[:16],
        "status": "pending",
        "created_at": ts,
        "input_sha": input_sha(scenario_text, brief_text),
        "creates": creates,
        "changes": changes,
        "keymap": built["keymap"],
        "grounding": built["grounding"],
        "warnings": built["warnings"],
    }
    pipeline.record_pending(PENDING_META, pending)
    return pending


def accept_breakdown(pipeline, repo) -> dict:
    """Commit the pending batch as the user. All-or-nothing; 409 leaves it pending."""
    pending = repo.load_meta(PENDING_META)
    if not pending or pending.get("status") != "pending":
        raise BreakdownError("no pending breakdown to accept")
    summary = {k: v for k, v in pending.items() if k not in ("creates", "changes", "keymap")}
    summary["counts"] = {"created": len(pending["creates"]), "changed": len(pending["changes"])}
    res = pipeline.commit_batch(
        actor="user",
        creates=pending["creates"],
        changes=pending["changes"],
        meta={KEYMAP_META: pending["keymap"],
              PENDING_META: dict(summary, status="applied")},
        reasoning=f"accept breakdown {pending['run_id']}",
    )
    return res


def reject_breakdown(pipeline, repo) -> dict:
    pending = repo.load_meta(PENDING_META)
    if not pending or pending.get("status") != "pending":
        raise BreakdownError("no pending breakdown to reject")
    doc = {k: v for k, v in pending.items() if k not in ("creates", "changes")}
    doc["status"] = "rejected"
    pipeline.record_pending(PENDING_META, doc)
    return {"status": "rejected", "run_id": pending["run_id"]}
