"""
manifest.py — Build graph.manifest.json from node files.

Deterministic: byte-identical when rebuilt from same nodes.
Reads 'to' key from links. Computes incoming_index and children_order.
"""

import json
from datetime import datetime, timezone
from pathlib import Path
from collections import defaultdict


def _deterministic_generated_at(nodes: list[dict]) -> str:
    """Derive generated_at from node content (max meta.updated_at).

    This makes the manifest byte-identical when rebuilt from the same
    node set — no wall-clock timestamps leak into the output.
    """
    stamps = [n.get("meta", {}).get("updated_at", "") for n in nodes]
    stamps = [s for s in stamps if s]
    return max(stamps) if stamps else "1970-01-01T00:00:00+00:00"


def manifest_bytes(manifest: dict) -> bytes:
    """Serialize a manifest to its canonical byte form (deterministic)."""
    text = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True)
    return (text + "\n").encode("utf-8")


def build_manifest(nodes: list[dict], project_id: str = "") -> dict:
    """Build a complete graph manifest from a list of nodes.

    Returns a dict ready to be serialized as graph.manifest.json.
    Format is directly consumable by React Flow / Cytoscape adapters.
    Deterministic: same nodes in → byte-identical manifest out.
    """
    now = _deterministic_generated_at(nodes)

    # Build node entries
    node_entries = []
    for n in sorted(nodes, key=lambda x: x.get("id", "")):
        entry = {
            "id": n.get("id", ""),
            "type": n.get("type", ""),
            "title": n.get("title", ""),
            "summary": n.get("summary", ""),
            "parent": n.get("parent"),
            "file": f"{n.get('id', '')}.node.json",
            "rev": n.get("rev", 0),
            "status": n.get("state", {}).get("status", "draft"),
            "locked": n.get("state", {}).get("locked", False),
            "stale": n.get("state", {}).get("stale", False)
        }
        node_entries.append(entry)

    # Build edges (containment + reference)
    edges = []
    for n in nodes:
        nid = n.get("id", "")
        # Containment edges
        for child_id in n.get("children", []):
            edges.append({
                "source": nid,
                "target": child_id,
                "relation": "contains"
            })
        # Reference edges
        for link in n.get("links", []):
            edges.append({
                "source": nid,
                "target": link.get("to", ""),
                "relation": link.get("rel", "")
            })

    # Build incoming_index (reverse lookup)
    incoming = defaultdict(list)
    for edge in edges:
        target = edge["target"]
        incoming[target].append({
            "source": edge["source"],
            "relation": edge["relation"]
        })

    # Build children_order
    children_order = {}
    for n in nodes:
        children_order[n.get("id", "")] = list(n.get("children", []))

    manifest = {
        "schema_version": "3.0.0",
        "project_id": project_id or "unknown",
        "generated_at": now,
        "total_nodes": len(nodes),
        "total_edges": len(edges),
        "nodes": node_entries,
        "edges": sorted(edges, key=lambda e: (e["source"], e["target"], e["relation"])),
        "incoming_index": {k: sorted(v, key=lambda x: x["source"]) for k, v in sorted(incoming.items())},
        "children_order": dict(sorted(children_order.items()))
    }

    return manifest


def save_manifest(manifest: dict, output_dir: str | Path) -> Path:
    """Save manifest as graph.manifest.json. Deterministic output."""
    out_path = Path(output_dir) / "_index" / "graph.manifest.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with open(out_path, "wb") as f:
        f.write(manifest_bytes(manifest))

    return out_path


def rebuild_manifest(repo, project_id: str = "") -> dict:
    """Scan repository, build and save manifest. Returns manifest dict.

    Uses repo.save_manifest() when the repository supports it
    (FileRepository, PostgresRepository); falls back to file output.
    """
    nodes = repo.scan_all()
    manifest = build_manifest(nodes, project_id)
    if hasattr(repo, "save_manifest"):
        repo.save_manifest(manifest)
    else:
        save_manifest(manifest, repo.root)
    return manifest
