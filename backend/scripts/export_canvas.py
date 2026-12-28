#!/usr/bin/env python3
"""
export_canvas.py — Export the graph as Obsidian Canvas (.canvas) format.

Layered layout by containment depth.
Nodes positioned in a grid with edges as connections.
"""

import json
import math
from pathlib import Path
from datetime import datetime, timezone


NODE_COLORS = {
    "project": "#4A90D9",
    "category": "#7B68EE",
    "character": "#E74C3C",
    "environment": "#2ECC71",
    "lighting": "#F39C12",
    "camera_rule": "#9B59B6",
    "material": "#1ABC9C",
    "vfx": "#E67E22",
    "sound_rule": "#3498DB",
    "prop": "#95A5A6",
    "palette": "#E91E63",
    "scene": "#00BCD4",
    "shot": "#FF5722",
    "beat": "#FFC107",
    "facet": "#795548",
    "costume": "#607D8B",
    "voice": "#8BC34A",
    "zone": "#009688",
    "input_doc": "#607D8B",
    "prompt": "#FF9800"
}

STATUS_BORDER = {
    "draft": "#FFC107",
    "inferred": "#2196F3",
    "in_review": "#FF9800",
    "approved": "#4CAF50",
    "locked": "#F44336"
}


def export_canvas(nodes: list[dict], output_path: str | Path) -> dict:
    """Export nodes as Obsidian Canvas format.

    Layout: layered by containment depth.
    - L0 (project): center top
    - L1 (categories): row below
    - L2 (entities): rows below, grouped by category
    - L3+ (facets, shots): columns under entities
    """
    node_map = {n["id"]: n for n in nodes}

    # Compute depth for each node
    depths = {}
    def get_depth(nid, visited=None):
        if visited is None:
            visited = set()
        if nid in depths:
            return depths[nid]
        if nid in visited:
            return 0
        visited.add(nid)
        node = node_map.get(nid, {})
        parent = node.get("parent")
        if not parent:
            depths[nid] = 0
            return 0
        d = get_depth(parent, visited) + 1
        depths[nid] = d
        return d

    for n in nodes:
        get_depth(n["id"])

    # Group by depth
    by_depth = {}
    for nid, depth in depths.items():
        by_depth.setdefault(depth, []).append(nid)

    # Layout parameters
    NODE_W = 200
    NODE_H = 80
    H_GAP = 40
    V_GAP = 60
    START_X = 100
    START_Y = 50

    canvas_nodes = []
    node_positions = {}

    for depth in sorted(by_depth.keys()):
        ids_at_depth = sorted(by_depth[depth])
        row_y = START_Y + depth * (NODE_H + V_GAP)

        for i, nid in enumerate(ids_at_depth):
            x = START_X + i * (NODE_W + H_GAP)
            y = row_y
            node_positions[nid] = (x, y)

            node = node_map.get(nid, {})
            ntype = node.get("type", "unknown")
            title = node.get("title", nid)
            summary = node.get("summary", "")
            status = node.get("state", {}).get("status", "draft")

            canvas_nodes.append({
                "id": nid,
                "type": "text",
                "x": x,
                "y": y,
                "width": NODE_W,
                "height": NODE_H,
                "text": f"# {title}\n{summary}\n\n*{ntype} • {status}*",
                "color": NODE_COLORS.get(ntype, "#888888")
            })

    # Build edges
    canvas_edges = []
    for node in nodes:
        nid = node.get("id", "")
        # Containment
        for cid in node.get("children", []):
            if nid in node_positions and cid in node_positions:
                canvas_edges.append({
                    "id": f"edge_{nid}_{cid}",
                    "fromNode": nid,
                    "toNode": cid,
                    "color": "#666666",
                    "style": "solid"
                })
        # References
        for link in node.get("links", []):
            to = link.get("to", "")
            rel = link.get("rel", "")
            if nid in node_positions and to in node_positions:
                canvas_edges.append({
                    "id": f"edge_{nid}_{to}_{rel}",
                    "fromNode": nid,
                    "toNode": to,
                    "color": "#AAAAAA",
                    "style": "dashed",
                    "label": rel
                })

    canvas = {
        "nodes": canvas_nodes,
        "edges": canvas_edges
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(canvas, f, ensure_ascii=False, indent=2)

    return canvas


def main():
    import argparse
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from core.store.file_repository import FileRepository

    parser = argparse.ArgumentParser(description="Export graph to Obsidian Canvas")
    parser.add_argument("project_dir", help="Project root")
    parser.add_argument("--output", default=None, help="Output .canvas file")
    args = parser.parse_args()

    repo = FileRepository(args.project_dir)
    nodes = repo.scan_all()

    output = args.output or str(Path(args.project_dir) / "_index" / "graph.canvas")
    Path(output).parent.mkdir(parents=True, exist_ok=True)

    canvas = export_canvas(nodes, output)
    print(f"Exported {len(canvas['nodes'])} nodes, {len(canvas['edges'])} edges → {output}")


if __name__ == "__main__":
    main()
