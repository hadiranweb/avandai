"""
canonical.py — Canonical byte form of a node document (T3 clarification v1.1).

Canonical form: sorted keys, UTF-8 without ASCII escaping, fixed indent (2),
trailing newline. Comparisons in tests and the on-disk format both use this.
Only node documents are canonicalized; graph.manifest.json is not a node.
"""

import json


def canonical_bytes(doc: dict) -> bytes:
    text = json.dumps(doc, sort_keys=True, ensure_ascii=False, indent=2)
    return (text + "\n").encode("utf-8")


def export_canonical(repo) -> dict:
    """Map node id -> canonical bytes for every node in the repository."""
    return {
        n["id"]: canonical_bytes(n)
        for n in sorted(repo.scan_all(), key=lambda n: n["id"])
    }
