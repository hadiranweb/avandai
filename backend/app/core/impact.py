"""
impact.py — Impact analysis and stale propagation.

BFS over incoming_index + depends_on edges.
Marks downstream nodes stale without touching locked nodes.
"""

from collections import deque, defaultdict


class ImpactAnalyzer:
    def __init__(self, nodes: list[dict]):
        self.node_map = {n["id"]: n for n in nodes}
        self._build_indices()

    def _build_indices(self):
        """Build reverse lookup: who references me?"""
        self.incoming = defaultdict(list)  # node_id -> [(source_id, rel)]
        self.children_of = defaultdict(list)  # parent_id -> [child_ids]

        for node in self.node_map.values():
            nid = node.get("id", "")
            # Parent -> child
            for cid in node.get("children", []):
                self.children_of[nid].append(cid)
            # Links -> target
            for link in node.get("links", []):
                target = link.get("to", "")
                if target:
                    self.incoming[target].append((nid, link.get("rel", "")))

    def find_impacted(self, changed_node_id: str) -> dict:
        """BFS from changed node through incoming edges + children.

        Returns:
        {
            "direct": [ids directly referencing the changed node],
            "transitive": [ids transitively affected],
            "locked_conflicts": [ids that are locked and can't be marked stale],
            "total": count
        }
        """
        direct = []
        transitive = []
        locked_conflicts = []
        visited = set()
        queue = deque()

        # Seed: direct references + children
        for source_id, rel in self.incoming.get(changed_node_id, []):
            direct.append(source_id)
            if source_id not in visited:
                queue.append(source_id)
                visited.add(source_id)

        for child_id in self.children_of.get(changed_node_id, []):
            if child_id not in visited:
                queue.append(child_id)
                visited.add(child_id)

        # BFS through transitive dependencies
        while queue:
            current = queue.popleft()
            node = self.node_map.get(current)
            if not node:
                continue

            state = node.get("state", {})
            if state.get("locked", False):
                locked_conflicts.append(current)
                continue  # Don't propagate through locked nodes

            transitive.append(current)

            # Continue BFS
            for source_id, rel in self.incoming.get(current, []):
                if source_id not in visited:
                    queue.append(source_id)
                    visited.add(source_id)

            for child_id in self.children_of.get(current, []):
                if child_id not in visited:
                    queue.append(child_id)
                    visited.add(child_id)

        return {
            "changed_node": changed_node_id,
            "direct": sorted(set(direct)),
            "transitive": sorted(set(transitive)),
            "locked_conflicts": sorted(set(locked_conflicts)),
            "total": len(set(direct) | set(transitive))
        }

    def mark_stale(self, impacted: dict) -> list[str]:
        """Mark all transitive nodes as stale. Returns list of modified node IDs.

        Does NOT touch locked nodes.
        """
        modified = []
        all_affected = set(impacted.get("transitive", []))

        for nid in all_affected:
            node = self.node_map.get(nid)
            if not node:
                continue
            state = node.get("state", {})
            if state.get("locked", False):
                continue  # Skip locked nodes

            node["state"]["stale"] = True
            node["state"]["stale_reason"] = f"Upstream change in {impacted['changed_node']}"
            modified.append(nid)

        return sorted(modified)

    def get_impact_preview(self, changed_node_id: str, threshold: int = 5) -> dict:
        """Get impact analysis with warning if > threshold nodes affected."""
        impact = self.find_impacted(changed_node_id)
        impact["exceeds_threshold"] = impact["total"] > threshold
        impact["threshold"] = threshold
        return impact
