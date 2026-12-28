"""
locking.py — Optimistic locking via rev field (If-Match pattern).
"""


class LockError(Exception):
    pass


class LockingEngine:
    def check_rev(self, current_node: dict, expected_rev: int) -> None:
        """Verify the node hasn't been modified since we read it."""
        actual_rev = current_node.get("rev", 0)
        if actual_rev != expected_rev:
            raise LockError(
                f"Conflict on {current_node.get('id', '?')}: "
                f"expected rev={expected_rev}, current rev={actual_rev}. "
                f"Node was modified by another writer."
            )

    def bump_rev(self, node: dict) -> dict:
        """Increment revision after successful write."""
        node = dict(node)  # shallow copy
        node["rev"] = node.get("rev", 0) + 1
        return node
