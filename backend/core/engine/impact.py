"""
impact.py — Impact analysis and stale propagation.

Dependents are nodes that REFERENCE a changed node through `links`
(transitively). Containment children are NOT dependents: a shot's
dialogue change does not make its beats stale (T3 clarification).

Locked nodes are never marked stale and never propagated through; they are
reported as locked_conflicts so the caller can create conflict items.
"""

from collections import deque, defaultdict


class ImpactAnalyzer:
    def __init__(self, nodes: list[dict]):
        self.node_map = {n["id"]: n for n in nodes}
        self._build_indices()

    def _build_indices(self):
        self.incoming = defaultdict(list)  # target_id -> [(source_id, rel)]
        for node in self.node_map.values():
            nid = node.get("id", "")
            for link in node.get("links", []):
                target = link.get("to", "")
                if target:
                    self.incoming[target].append((nid, link.get("rel", "")))

    def find_impacted(self, changed_node_id: str) -> dict:
        """BFS over incoming reference links from the changed node.

        Returns direct / transitive dependents, locked_conflicts and total.
        """
        direct = []
        transitive = []
        locked_conflicts = []
        visited = {changed_node_id}
        queue = deque()

        for source_id, _rel in self.incoming.get(changed_node_id, []):
            direct.append(source_id)
            if source_id not in visited:
                visited.add(source_id)
                queue.append(source_id)

        while queue:
            current = queue.popleft()
            node = self.node_map.get(current)
            if not node:
                continue
            if node.get("state", {}).get("locked", False):
                locked_conflicts.append(current)
                continue  # do not propagate through locked nodes
            transitive.append(current)
            for source_id, _rel in self.incoming.get(current, []):
                if source_id not in visited:
                    visited.add(source_id)
                    queue.append(source_id)

        return {
            "changed_node": changed_node_id,
            "direct": sorted(set(direct)),
            "transitive": sorted(set(transitive)),
            "locked_conflicts": sorted(set(locked_conflicts)),
            "total": len(set(direct) | set(transitive)),
        }

    def mark_stale(self, impacted: dict) -> list[str]:
        """Set state.stale on transitive nodes in this analyzer's map (flags only)."""
        modified = []
        for nid in sorted(set(impacted.get("transitive", []))):
            node = self.node_map.get(nid)
            if not node or node.get("state", {}).get("locked", False):
                continue
            node["state"]["stale"] = True
            node["state"]["stale_reason"] = f"Upstream change in {impacted['changed_node']}"
            modified.append(nid)
        return modified

    def get_impact_preview(self, changed_node_id: str, threshold: int = 5) -> dict:
        impact = self.find_impacted(changed_node_id)
        impact["exceeds_threshold"] = impact["total"] > threshold
        impact["threshold"] = threshold
        return impact
