"""
commit_pipeline.py — The single commit path for every node mutation.

Order (per PARDEKHAN-MVP-001):
    1. RBAC            — can_write + locked/approved check        → 403
    2. Apply patch     — in memory only (write scope, id guard,
                         envelope schema, type schema)             → 400
    3. Graph validate  — referential integrity of the new node     → 400
    4. If-Match rev    — optimistic locking check                  → 409
    5. Atomic write    — repo.save (single upsert / file rename)
    6. Reindex         — deterministic manifest rebuild
    7. Impact/stale    — BFS propagation, mark downstream stale
    8. Emit event      — node.patched on the event bus

Nothing is written before step 5, so any failure leaves storage untouched.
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
    def __init__(self, repo, patch_engine, rbac, locking, events, project_id: str = ""):
        self.repo = repo
        self.patch_engine = patch_engine
        self.rbac = rbac
        self.locking = locking
        self.events = events
        self.project_id = project_id

    # ----- public API -----------------------------------------------------

    def commit(
        self,
        node_id: str,
        patch: list[dict],
        agent_type: str,
        expected_rev: int = None,
        reasoning: str = "",
    ) -> dict:
        """Run the full commit pipeline. Returns a result dict.

        Raises CommitError with status_code 403/409/400/404 on failure.
        """
        node = self.repo.load(node_id)
        if not node:
            raise CommitError(404, f"Node '{node_id}' not found")

        # 1. RBAC — write permission + locked/approved guard
        if not self.rbac.can_write(agent_type, node.get("type", "")):
            raise CommitError(
                403,
                f"Agent '{agent_type}' cannot write nodes of type '{node.get('type')}'",
            )
        locked_err = self.rbac.check_locked(node, agent_type)
        if locked_err:
            raise CommitError(403, locked_err)

        # 2. Apply patch in memory (write scope, id guard, schemas)
        try:
            new_node = self.patch_engine.apply_and_validate(node, patch, agent_type)
        except ValueError as e:
            raise CommitError(400, str(e))

        # 3. Graph validation — referential integrity of the new node
        graph_errors = self._validate_graph_refs(new_node)
        if graph_errors:
            raise CommitError(400, f"Graph validation failed: {graph_errors}")

        # 4. If-Match rev check (optimistic locking)
        if expected_rev is not None:
            try:
                self.locking.check_rev(node, expected_rev)
            except LockError as e:
                raise CommitError(409, str(e))

        # 5. Atomic write
        saved = self.repo.save(new_node)

        # 6. Reindex manifest (deterministic)
        manifest = rebuild_manifest(self.repo, self.project_id)

        # 7. Impact / stale propagation
        stale_ids = self._propagate_stale(node_id)

        # 7b. Stale propagation changed node state, so the stored manifest must
        #     be refreshed too — otherwise its `stale` flags lag behind storage.
        if stale_ids:
            manifest = rebuild_manifest(self.repo, self.project_id)

        # 8. Emit event
        self.events.emit(
            "node.patched",
            {
                "id": node_id,
                "patch": patch,
                "by": agent_type,
                "reasoning": reasoning,
                "new_rev": saved.get("rev"),
                "stale_propagated": stale_ids,
            },
            node_id=node_id,
            project_id=self.project_id or None,
        )

        return {
            "status": "applied",
            "node_id": node_id,
            "new_rev": saved.get("rev"),
            "stale_propagated": stale_ids,
            "manifest_nodes": manifest.get("total_nodes"),
        }

    # Lifecycle transitions allowed for status changes (approve/lock/unlock flow).
    VALID_TRANSITIONS = {
        "draft": ["in_review"],
        "inferred": ["draft", "in_review"],
        "in_review": ["approved", "draft"],
        "approved": ["draft"],  # can be reverted
    }

    def change_status(
        self,
        node_id: str,
        new_status: str,
        agent_type: str,
        expected_rev: int = None,
        reasoning: str = "",
    ) -> dict:
        """Lifecycle transition through the same single write path.

        Raises CommitError: 404 missing, 400 illegal transition, 409 rev conflict.
        """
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
            node_id=node_id,
            project_id=self.project_id or None,
        )
        return {
            "status": new_status,
            "previous_status": old_status,
            "node_id": node_id,
            "new_rev": saved["rev"],
            "locked": new_node["state"]["locked"],
        }

    # ----- internals ------------------------------------------------------

    def _validate_graph_refs(self, node: dict) -> list[str]:
        """Check parent/children/link targets exist. Returns error list."""
        errors = []
        node_id = node.get("id", "?")

        parent = node.get("parent")
        if parent and not self.repo.exists(parent):
            errors.append(f"[{node_id}] parent '{parent}' does not exist")

        for child_id in node.get("children", []):
            if not self.repo.exists(child_id):
                errors.append(f"[{node_id}] child '{child_id}' does not exist")

        for link in node.get("links", []):
            target = link.get("to", "")
            if target and not self.repo.exists(target):
                errors.append(
                    f"[{node_id}] link '{link.get('rel', '?')}' -> '{target}' does not exist"
                )

        return errors

    def _propagate_stale(self, changed_node_id: str) -> list[str]:
        """BFS from the changed node; mark downstream nodes stale and persist."""
        nodes = self.repo.scan_all()
        analyzer = ImpactAnalyzer(nodes)
        impact = analyzer.find_impacted(changed_node_id)
        modified = analyzer.mark_stale(impact)

        by_id = {n["id"]: n for n in nodes}
        for nid in modified:
            self.repo.save(by_id[nid])

        return modified
