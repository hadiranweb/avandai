#!/usr/bin/env python3
"""
assemble.py — Convert graph nodes back to a legacy single-file project.json.

Useful for backward compatibility with tools that expect the monolithic format.

Usage:
    python assemble.py ./nodes/ --output project.json
"""

import json
import sys
from pathlib import Path
from collections import defaultdict


def load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def find_nodes(root_dir: Path) -> dict[str, dict]:
    """Load all .node.json files into a map by ID."""
    nodes = {}
    for nf in sorted(root_dir.rglob("*.node.json")):
        if nf.name == "index.node.json":
            continue
        try:
            node = load_json(str(nf))
            nodes[node["id"]] = node
        except (json.JSONDecodeError, KeyError):
            print(f"WARNING: Skipping {nf}", file=sys.stderr)
    return nodes


def assemble(nodes: dict[str, dict]) -> dict:
    """Build a monolithic project.json from graph nodes."""
    project = nodes.get("project_root", {})
    project_data = project.get("data", {})

    result = {
        "meta": {
            "project_id": project.get("id", "project_root"),
            "title": project.get("title", "Untitled"),
            "schema_version": project_data.get("schema_version", "2.0"),
            "mode": project_data.get("mode", "create")
        },
        "source": {
            "script_sha256": "",
            "language": "fa",
            "verified_by_user": True
        },
        "bibles": {
            "style": {},
            "characters": [],
            "environments": [],
            "audio": {}
        },
        "shots": [],
        "review": {
            "inferred_fields": [],
            "open_questions": [],
            "changes_since_last": [],
            "warnings": [],
            "total_duration_sec": project_data.get("total_duration_sec", 0),
            "shot_count": project_data.get("shot_count", 0),
            "character_count": project_data.get("character_count", 0),
            "location_count": project_data.get("location_count", 0)
        }
    }

    # Extract characters
    for nid, node in nodes.items():
        if node.get("type") == "character":
            char = {
                "id": nid,
                "name": node.get("title", ""),
                "demographics": node["data"].get("demographics", ""),
                "role": node["data"].get("role", "supporting"),
                "visual_dna": {},
                "voice": {},
                "personality": node["data"].get("personality", ""),
                "props": node["data"].get("props", []),
                "approved": node.get("state", {}).get("status") == "approved"
            }
            # Find visual_dna child
            for child_id in node.get("children", []):
                if child_id in nodes:
                    child = nodes[child_id]
                    if child.get("type") == "facet":
                        char["visual_dna"] = child.get("data", {})
                    elif child.get("type") == "voice":
                        char["voice"] = child.get("data", {})
            result["bibles"]["characters"].append(char)

    # Extract environments
    for nid, node in nodes.items():
        if node.get("type") == "environment":
            env = {
                "id": nid,
                "title": node.get("title", ""),
                "architecture": node["data"].get("architecture", ""),
                "time_of_day": node["data"].get("time_of_day", ""),
                "season": node["data"].get("season", ""),
                "weather": node["data"].get("weather", ""),
                "lighting": {},
                "color_mood": node["data"].get("color_mood", ""),
                "sound_ambience": node["data"].get("sound_ambience", ""),
                "approved": node.get("state", {}).get("status") == "approved"
            }
            # Find lighting child
            for child_id in node.get("children", []):
                if child_id in nodes:
                    child = nodes[child_id]
                    if child.get("type") == "lighting":
                        env["lighting"] = child.get("data", {})
            result["bibles"]["environments"].append(env)

    # Extract style/palette
    for nid, node in nodes.items():
        if node.get("type") == "palette":
            data = node.get("data", {})
            result["bibles"]["style"] = {
                "art_style": data.get("art_style", ""),
                "color_palette": data.get("colors", []),
                "aspect_ratio": "16:9",
                "render_style": data.get("render_style", ""),
                "grain_texture": data.get("grain_texture", ""),
                "mood_keywords": data.get("mood_keywords", [])
            }

    # Extract audio
    for nid, node in nodes.items():
        if node.get("type") == "sound":
            result["bibles"]["audio"] = node.get("data", {})

    # Extract shots
    for nid, node in nodes.items():
        if node.get("type") == "shot":
            data = node.get("data", {})
            char_ids = []
            loc_id = None
            for link in node.get("links", []):
                if link.get("rel") == "features":
                    char_ids.append(link["to"])
                elif link.get("rel") == "located_in":
                    loc_id = link["to"]

            shot = {
                "id": nid,
                "scene": 1,  # Will be updated below
                "order": 1,
                "character_ids": char_ids,
                "location_id": loc_id,
                "action": data.get("action", ""),
                "camera": data.get("camera", {}),
                "dialogue": data.get("dialogue", []),
                "sfx": data.get("sfx", []),
                "vfx_notes": data.get("vfx_notes", ""),
                "duration_sec": data.get("duration_sec", 0),
                "approved": node.get("state", {}).get("status") == "approved"
            }

            # Determine scene number from parent
            parent_id = node.get("parent", "")
            if parent_id.startswith("sc"):
                try:
                    shot["scene"] = int(parent_id[2:4])
                except (ValueError, IndexError):
                    shot["scene"] = 1

            result["shots"].append(shot)

    # Sort shots by scene then ID
    result["shots"].sort(key=lambda s: (s["scene"], s["id"]))

    # Assign order within scenes
    scene_counts = defaultdict(int)
    for shot in result["shots"]:
        scene_counts[shot["scene"]] += 1
        shot["order"] = scene_counts[shot["scene"]]

    # Update counts
    result["review"]["shot_count"] = len(result["shots"])
    result["review"]["character_count"] = len(result["bibles"]["characters"])
    result["review"]["location_count"] = len(result["bibles"]["environments"])
    result["review"]["total_duration_sec"] = sum(s["duration_sec"] for s in result["shots"])

    return result


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Convert graph nodes to legacy project.json")
    parser.add_argument("nodes_dir", help="Directory containing .node.json files")
    parser.add_argument("--output", default="project.json", help="Output file path")
    args = parser.parse_args()

    nodes = find_nodes(Path(args.nodes_dir))
    if not nodes:
        print("ERROR: No nodes found", file=sys.stderr)
        sys.exit(2)

    result = assemble(nodes)

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(f"✅ Assembled {len(nodes)} nodes → {args.output}")
    print(f"   Characters: {result['review']['character_count']}")
    print(f"   Environments: {result['review']['location_count']}")
    print(f"   Shots: {result['review']['shot_count']}")
    print(f"   Total duration: {result['review']['total_duration_sec']:.1f}s")


if __name__ == "__main__":
    main()
