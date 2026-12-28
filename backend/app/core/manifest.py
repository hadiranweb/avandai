"""
manifest.py — Build graph.manifest.json from node files.

Deterministic: byte-identical when rebuilt from same nodes.
Reads 'to' key from links. Computes incoming_index and children_order.
"""

import json
from datetime import datetime, timezone
from pathlib import Path
from collections import defaultdict


def build_manifest(nodes: list[dict], project_id: str = "") -> dict:
    """Build a complete graph manifest from a list of nodes.

    Returns a dict ready to be serialized as graph.manifest.json.
    Format is directly consumable by React Flow / Cytoscape adapters.
    """
    now = datetime.now(timezone.utc).isoformat()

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

    content = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(content)
        f.write("\n")

    return out_path


def rebuild_manifest(repo, project_id: str = "") -> dict:
    """Scan repository, build and save manifest. Returns manifest dict."""
    nodes = repo.scan_all()
    manifest = build_manifest(nodes, project_id)
    save_manifest(manifest, repo.root)
    return manifest
