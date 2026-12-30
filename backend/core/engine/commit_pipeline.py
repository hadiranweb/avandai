"""
commit_pipeline.py — The single write path for every node mutation.

Single-node commit order (PARDEKHAN-MVP-001):
    1. RBAC               — can_write + locked/approved check      → 403
    2. Apply patch        — in memory (write scope, id guard, schemas) → 400
    3. Graph validation   — referential integrity of the candidate   → 400
    4. If-Match rev       — optimistic locking                       → 409
    5. Atomic write       — ONE save_many: changed node + stale flags + meta
    6. Reindex            — deterministic manifest rebuild
    7. Events             — node.patched / node.created / conflict.created

commit_batch() applies the same order to a set of creates and patches
(all-or-nothing). A change that targets a locked node is NOT written: it is
returned as a conflict item while the rest of the batch proceeds.

Stale propagation sets state.stale / state.stale_reason only. It never
changes rev or meta.updated_at, so pending patches keep their base_rev.
"""

import copy

from .locking import LockError
from .manifest import rebuild_manifest
from .impact import ImpactAnalyzer


class CommitError(Exception):
    """A commit failure carrying the HTTP status it maps to."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class CommitPipeline:
    # Lifecycle transitions allowed for status changes.
    VALID_TRANSITIONS = {
        "draft": ["in_review"],
        "inferred": ["draft", "in_review"],
        "in_review": ["approved", "draft"],
        "approved": ["draft"],  # can be reverted (unlock)
    }

    def __init__(self, repo, patch_engine, rbac, locking, events, project_id: str = ""):
        self.repo = repo
        self.patch_engine = patch_engine
        self.rbac = rbac
        self.locking = locking
        self.events = events
        self.project_id = project_id

    # ================================================================ single

    def commit(self, node_id: str, patch: list[dict], agent_type: str,
               expected_rev: int = None, reasoning: str = "") -> dict:
        node = self.repo.load(node_id)
        if not node:
            raise CommitError(404, f"Node '{node_id}' not found")

        if not self.rbac.can_write(agent_type, node.get("type", "")):
            raise CommitError(
                403,
                f"Agent '{agent_type}' cannot write nodes of type '{node.get('type')}'",
            )
        locked_err = self.rbac.check_locked(node, agent_type)
        if locked_err:
            raise CommitError(403, locked_err)

        try:
            new_node = self.patch_engine.apply_and_validate(node, patch, agent_type)
        except ValueError as e:
            raise CommitError(400, str(e))

        graph_errors = self._check_refs(new_node, staged={})
        if graph_errors:
            raise CommitError(400, f"Graph validation failed: {graph_errors}")

        if expected_rev is not None:
            try:
                self.locking.check_rev(node, expected_rev)
            except LockError as e:
                raise CommitError(409, str(e))

        res = self._persist(
            staged={node_id: new_node}, created=[], changed=[node_id],
            actor=agent_type, reasoning=reasoning, meta=None, conflicts=[],
        )
        return {
            "status": "applied",
            "node_id": node_id,
            "new_rev": new_node["rev"],
            "stale_propagated": res["stale_propagated"],
            "manifest_nodes": res["manifest_nodes"],
        }

    def change_status(self, node_id: str, new_status: str, agent_type: str,
                      expected_rev: int = None, reasoning: str = "") -> dict:
        node = self.repo.load(node_id)
        if not node:
            raise CommitError(404, f"Node '{node_id}' not found")

        old_status = node["state"]["status"]
        allowed = self.VALID_TRANSITIONS.get(old_status, [])
        if new_status not in allowed:
            raise CommitError(
                400,
                f"Cannot transition from '{old_status}' to '{new_status}'. Allowed: {allowed}",
            )

        if expected_rev is not None:
            try:
                self.locking.check_rev(node, expected_rev)
            except LockError as e:
                raise CommitError(409, str(e))

        new_node = copy.deepcopy(node)
        new_node["state"]["status"] = new_status
        new_node["state"]["locked"] = (new_status == "approved")
        new_node["rev"] = node.get("rev", 0) + 1
        new_node["meta"]["updated_by"] = f"agent:{agent_type}"
        saved = self.repo.save(new_node)

        rebuild_manifest(self.repo, self.project_id)
        self.events.emit(
            "node.status_changed",
            {"id": node_id, "from": old_status, "to": new_status,
             "by": agent_type, "reasoning": reasoning, "new_rev": saved["rev"]},
            node_id=node_id, project_id=self.project_id or None,
        )
        return {
            "status": new_status,
            "previous_status": old_status,
            "node_id": node_id,
            "new_rev": saved["rev"],
            "locked": new_node["state"]["locked"],
        }

    # ================================================================ batch

    def commit_batch(self, actor: str, creates: list = (), changes: list = (),
                     meta: dict = None, reasoning: str = "") -> dict:
        """All-or-nothing batch.

        creates: full node documents that must not exist yet.
        changes: [{"node_id", "base_rev", "patch"}]. base_rev must equal the
                 current rev, otherwise the whole batch is rejected (409).
        meta:    optional meta documents written in the same transaction.
        """
        staged: dict = {}
        created: list = []
        changed: list = []
        conflicts: list = []

        for doc in creates:
            nid = doc["id"]
            if not self.rbac.can_write(actor, doc.get("type", "")):
                raise CommitError(403, f"Actor '{actor}' cannot create type '{doc.get('type')}'")
            if nid in staged or self.repo.exists(nid):
                raise CommitError(409, f"Node '{nid}' already exists")
            try:
                self.patch_engine.validate_node(doc)
            except ValueError as e:
                raise CommitError(400, f"[{nid}] {e}")
            staged[nid] = copy.deepcopy(doc)
            created.append(nid)

        for ch in changes:
            nid = ch["node_id"]
            node = self.repo.load(nid)
            if not node:
                raise CommitError(404, f"Node '{nid}' not found")
            if node.get("rev", 0) != ch["base_rev"]:
                raise CommitError(
                    409,
                    f"conflicted: '{nid}' is at rev {node.get('rev', 0)}, "
                    f"patch was based on rev {ch['base_rev']}. Nothing written.",
                )
            locked_err = self.rbac.check_locked(node, actor)
            if locked_err:
                conflicts.append({"node_id": nid, "reason": "locked_target",
                                  "detail": locked_err, "proposed_patch": ch["patch"]})
                continue
            try:
                new_node = self.patch_engine.apply_and_validate(node, ch["patch"], actor)
            except ValueError as e:
                raise CommitError(400, f"[{nid}] {e}")
            staged[nid] = new_node
            changed.append(nid)

        for nid, doc in staged.items():
            errors = self._check_refs(doc, staged=staged)
            if errors:
                raise CommitError(400, f"Graph validation failed: {errors}")

        res = self._persist(staged=staged, created=created, changed=changed,
                            actor=actor, reasoning=reasoning, meta=meta,
                            conflicts=conflicts)
        return {
            "status": "applied",
            "created": sorted(created),
            "changed": [{"node_id": nid, "new_rev": staged[nid]["rev"]} for nid in sorted(changed)],
            "stale_propagated": res["stale_propagated"],
            "conflicts": conflicts,
            "manifest_nodes": res["manifest_nodes"],
        }

    def record_pending(self, name: str, doc: dict) -> None:
        """Store a pending record (meta document only). Never touches nodes."""
        self.repo.save_many([], meta={name: doc})

    # ================================================================ internals

    def _validate_graph_refs(self, node: dict) -> list[str]:
        """Backward-compatible name used by T2 tests."""
        return self._check_refs(node, staged={})

    def _check_refs(self, node: dict, staged: dict) -> list[str]:
        """Parent/children/link targets must exist in staged set or repository."""
        def exists(nid):
            return nid in staged or self.repo.exists(nid)

        errors = []
        node_id = node.get("id", "?")
        parent = node.get("parent")
        if parent and not exists(parent):
            errors.append(f"[{node_id}] parent '{parent}' does not exist")
        for child_id in node.get("children", []):
            if not exists(child_id):
                errors.append(f"[{node_id}] child '{child_id}' does not exist")
        for link in node.get("links", []):
            target = link.get("to", "")
            if target and not exists(target):
                errors.append(
                    f"[{node_id}] link '{link.get('rel', '?')}' -> '{target}' does not exist"
                )
        return errors

    def _persist(self, staged: dict, created: list, changed: list, actor: str,
                 reasoning: str, meta: dict, conflicts: list) -> dict:
        """Compute stale flags, write everything in one save_many, reindex, emit."""
        view = {n["id"]: n for n in self.repo.scan_all()}
        view.update({k: copy.deepcopy(v) for k, v in staged.items()})
        analyzer = ImpactAnalyzer(list(view.values()))

        stale_writes: dict = {}
        for cid in changed:
            impact = analyzer.find_impacted(cid)
            for nid in impact["transitive"]:
                if nid in staged or nid in stale_writes:
                    continue
                node = copy.deepcopy(view[nid])
                node["state"]["stale"] = True
                node["state"]["stale_reason"] = f"Upstream change in {cid}"
                stale_writes[nid] = node
            for nid in impact["locked_conflicts"]:
                if any(c["node_id"] == nid for c in conflicts):
                    continue
                conflicts.append({
                    "node_id": nid, "reason": "locked_dependent",
                    "detail": f"Node {nid} is locked; it depends on changed node {cid}. "
                              f"Not marked stale.",
                    "caused_by": cid, "proposed_patch": None,
                })

        items = [(n, True) for n in staged.values()]
        items += [(n, False) for n in stale_writes.values()]
        self.repo.save_many(items, meta=meta)

        manifest = rebuild_manifest(self.repo, self.project_id)

        for nid in sorted(created):
            self.events.emit("node.created", {"id": nid, "by": actor},
                             node_id=nid, project_id=self.project_id or None)
        for nid in sorted(changed):
            self.events.emit(
                "node.patched",
                {"id": nid, "by": actor, "reasoning": reasoning, "new_rev": staged[nid]["rev"]},
                node_id=nid, project_id=self.project_id or None)
        for c in conflicts:
            self.events.emit("conflict.created", dict(c),
                             node_id=c["node_id"], project_id=self.project_id or None)

        return {
            "stale_propagated": sorted(stale_writes.keys()),
            "manifest_nodes": manifest.get("total_nodes"),
        }
