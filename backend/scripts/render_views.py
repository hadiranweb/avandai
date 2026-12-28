#!/usr/bin/env python3
"""
render_views.py — Render each node to a .md file with Obsidian-compatible frontmatter and wiki-links.

Deterministic: no LLM, pure template rendering.
Output: one .md per node in the same directory as the .node.json.
"""

import json
from pathlib import Path
from datetime import datetime, timezone

TYPE_LABELS = {
    "project": "📁 Project",
    "category": "📂 Category",
    "character": "👤 Character",
    "environment": "🌍 Environment",
    "lighting": "💡 Lighting",
    "camera_rule": "🎥 Camera Rule",
    "material": "🎨 Material",
    "vfx": "✨ VFX",
    "sound_rule": "🔊 Sound Rule",
    "prop": "🎭 Prop",
    "palette": "🎨 Palette",
    "scene": "🎬 Scene",
    "shot": "📷 Shot",
    "beat": "⏱ Beat",
    "facet": "🔍 Facet",
    "costume": "👗 Costume",
    "voice": "🎙 Voice",
    "zone": "📍 Zone",
    "input_doc": "📄 Input Doc",
    "prompt": "✍️ Prompt"
}

STATUS_BADGES = {
    "draft": "🟡",
    "inferred": "🔵",
    "in_review": "🟠",
    "approved": "🟢",
    "locked": "🔒"
}


def render_node(node: dict, node_map: dict = None) -> str:
    """Render a single node to Markdown with frontmatter."""
    nid = node.get("id", "unknown")
    ntype = node.get("type", "unknown")
    title = node.get("title", "")
    summary = node.get("summary", "")
    state = node.get("state", {})
    status = state.get("status", "draft")
    locked = state.get("locked", False)
    stale = state.get("stale", False)
    rev = node.get("rev", 0)
    data = node.get("data", {})
    provenance = node.get("provenance", {})
    links = node.get("links", [])
    children = node.get("children", [])
    parent = node.get("parent")

    lines = []

    # Frontmatter
    lines.append("---")
    lines.append(f"id: \"{nid}\"")
    lines.append(f"type: \"{ntype}\"")
    lines.append(f"status: \"{status}\"")
    lines.append(f"rev: {rev}")
    if parent:
        lines.append(f"parent: \"{parent}\"")
    lines.append("---")
    lines.append("")

    # Title
    badge = STATUS_BADGES.get(status, "⚪")
    type_label = TYPE_LABELS.get(ntype, ntype)
    stale_flag = " ⚠️ STALE" if stale else ""
    lock_flag = " 🔒 LOCKED" if locked else ""
    lines.append(f"# {badge} {title}{stale_flag}{lock_flag}")
    lines.append(f"**Type:** {type_label}  ")
    lines.append(f"**ID:** `{nid}`  ")
    lines.append(f"**Rev:** {rev}  ")
    if summary:
        lines.append(f"**Summary:** {summary}  ")
    lines.append("")

    # Breadcrumb
    if parent:
        lines.append(f"**Parent:** [[{parent}]]  ")
    lines.append("")

    # Data section
    if data:
        lines.append("## Data")
        lines.append("")
        for key, value in data.items():
            prov = provenance.get(f"data.{key}", "")
            prov_badge = ""
            if prov == "inferred":
                prov_badge = " _[inferred]_"
            elif prov == "ambiguous":
                prov_badge = " _[ambiguous]_"

            if isinstance(value, (dict, list)):
                lines.append(f"### {key}{prov_badge}")
                lines.append("```json")
                lines.append(json.dumps(value, ensure_ascii=False, indent=2))
                lines.append("```")
                lines.append("")
            else:
                lines.append(f"- **{key}:** {value}{prov_badge}")
        lines.append("")

    # Children
    if children:
        lines.append("## Children")
        lines.append("")
        for cid in children:
            child = node_map.get(cid, {}) if node_map else {}
            child_title = child.get("title", cid) if isinstance(child, dict) else cid
            lines.append(f"- [[{cid}|{child_title}]]")
        lines.append("")

    # Links (outgoing)
    if links:
        lines.append("## Links")
        lines.append("")
        for link in links:
            rel = link.get("rel", "")
            to = link.get("to", "")
            target = node_map.get(to, {}) if node_map else {}
            target_title = target.get("title", to) if isinstance(target, dict) else to
            lines.append(f"- **{rel}:** [[{to}|{target_title}]]")
        lines.append("")

    # Incoming links
    if node_map:
        incoming = []
        for other_id, other_node in node_map.items():
            for link in other_node.get("links", []):
                if link.get("to") == nid:
                    incoming.append((other_id, link.get("rel", "")))
        if incoming:
            lines.append("## Referenced By")
            lines.append("")
            for src_id, rel in sorted(incoming):
                src = node_map.get(src_id, {})
                src_title = src.get("title", src_id) if isinstance(src, dict) else src_id
                lines.append(f"- [[{src_id}|{src_title}]] _({rel})_")
            lines.append("")

    # Meta
    meta = node.get("meta", {})
    lines.append("---")
    lines.append(f"_Updated: {meta.get('updated_at', 'unknown')}_  ")
    lines.append(f"_By: {meta.get('updated_by', 'unknown')}_")

    return "\n".join(lines)


def render_all(repo, output_dir: str = None):
    """Render all nodes to .md files."""
    nodes = repo.scan_all()
    node_map = {n["id"]: n for n in nodes}

    if output_dir:
        out_root = Path(output_dir)
    else:
        out_root = repo.root

    out_root.mkdir(parents=True, exist_ok=True)

    rendered = []
    for node in nodes:
        md = render_node(node, node_map)
        md_path = out_root / f"{node['id']}.md"
        md_path.parent.mkdir(parents=True, exist_ok=True)
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(md)
        rendered.append(str(md_path))

    return rendered


if __name__ == "__main__":
    import argparse
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from core.store.file_repository import FileRepository

    parser = argparse.ArgumentParser(description="Render nodes to Markdown")
    parser.add_argument("project_dir", help="Project root with .node.json files")
    parser.add_argument("--output", help="Output directory (default: same as input)")
    args = parser.parse_args()

    repo = FileRepository(args.project_dir)
    rendered = render_all(repo, args.output)
    print(f"Rendered {len(rendered)} nodes to Markdown")
    for r in rendered:
        print(f"  {r}")
