#!/usr/bin/env python3
"""
explode.py — Convert a legacy single-file project.json into graph nodes.

Creates one .node.json file per entity from the monolithic project.json.
Maintains backward compatibility with script-to-project skill output.

Usage:
    python explode.py project.json --output-dir ./nodes/

Output structure:
    nodes/
    ├── project.node.json
    ├── CAT_CHARACTERS.node.json
    ├── CHR_01.node.json
    ├── CHR_02.node.json
    ├── CAT_ENVIRONMENTS.node.json
    ├── ENV_01.node.json
    ├── CAT_SHOTS.node.json
    ├── sc01.node.json
    ├── sc01_sh01.node.json
    └── index.node.json  (summary index)
"""

import json
import sys
import hashlib
from pathlib import Path
from datetime import datetime, timezone


def load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(data: dict, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def make_envelope(id: str, type: str, schema: str, title: str, summary: str,
                  data: dict, parent: str = None, children: list = None,
                  links: list = None, provenance: dict = None,
                  status: str = "draft", rev: int = 0) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    return {
        "id": id,
        "type": type,
        "schema": schema,
        "rev": rev,
        "title": title,
        "summary": summary,
        "parent": parent,
        "children": children or [],
        "order": 0,
        "links": links or [],
        "data": data,
        "provenance": provenance or {},
        "state": {
            "status": status,
            "locked": False,
            "stale": False
        },
        "meta": {
            "created_at": now,
            "updated_at": now,
            "created_by": "explode:legacy_adapter",
            "updated_by": "explode:legacy_adapter"
        }
    }


def explode(project: dict, output_dir: Path):
    """Convert monolithic project.json to graph nodes."""
    nodes = []

    # --- L0: Project root ---
    meta = project.get("meta", {})
    project_node = make_envelope(
        id="project_root",
        type="project",
        schema="project@1.0",
        title=meta.get("title", "Untitled"),
        summary=f"Production: {meta.get('title', 'Untitled')} (schema {meta.get('schema_version', '2.0')})",
        data={
            "schema_version": meta.get("schema_version", "2.0"),
            "mode": meta.get("mode", "create"),
            "total_duration_sec": project.get("review", {}).get("total_duration_sec", 0),
            "shot_count": project.get("review", {}).get("shot_count", 0),
            "character_count": project.get("review", {}).get("character_count", 0),
            "location_count": project.get("review", {}).get("location_count", 0)
        },
        children=[
            "CAT_CHARACTERS",
            "CAT_ENVIRONMENTS",
            "CAT_STYLE",
            "CAT_AUDIO",
            "CAT_SHOTS"
        ],
        status="draft"
    )
    nodes.append(project_node)

    # --- L1: Categories ---
    categories = [
        ("CAT_CHARACTERS", "category", "category@1.0", "Characters", "Character entities"),
        ("CAT_ENVIRONMENTS", "category", "category@1.0", "Environments", "Location entities"),
        ("CAT_STYLE", "category", "category@1.0", "Style", "Visual style and color palette"),
        ("CAT_AUDIO", "category", "category@1.0", "Audio", "Music, SFX, ambience"),
        ("CAT_SHOTS", "category", "category@1.0", "Storyboard", "Scenes and shots"),
    ]
    for cat_id, cat_type, cat_schema, cat_title, cat_summary in categories:
        cat_node = make_envelope(
            id=cat_id, type=cat_type, schema=cat_schema,
            title=cat_title, summary=cat_summary,
            data={}, parent="project_root", children=[],
            status="draft"
        )
        nodes.append(cat_node)

    # --- L2: Characters ---
    bibles = project.get("bibles", {})
    char_children = []
    for char in bibles.get("characters", []):
        cid = char.get("id", "char_??")
        char_node = make_envelope(
            id=cid, type="character", schema="character@1.0",
            title=char.get("name", "Unknown"),
            summary=f"{char.get('name', '?')}: {char.get('demographics', '')}",
            data={
                "demographics": char.get("demographics", ""),
                "role": char.get("role", "supporting"),
                "personality": char.get("personality", ""),
                "props": char.get("props", [])
            },
            parent="CAT_CHARACTERS",
            children=[f"{cid}.visual_dna", f"{cid}.voice"],
            links=[
                {"rel": "palette", "to": "PAL_MAIN"}
            ] if bibles.get("style", {}).get("color_palette") else [],
            provenance={
                "data.demographics": "explicit" if char.get("demographics") else "inferred",
                "data.personality": "inferred"
            },
            status="approved" if char.get("approved", False) else "draft"
        )
        nodes.append(char_node)
        char_children.append(cid)

        # Visual DNA as child
        vdna = char.get("visual_dna", {})
        if vdna:
            vdna_node = make_envelope(
                id=f"{cid}.visual_dna", type="facet", schema="facet@1.0",
                title=f"{char.get('name', '?')} Visual DNA",
                summary=f"Face: {vdna.get('face', '?')[:50]}, Outfit: {vdna.get('outfit', '?')[:50]}",
                data=vdna,
                parent=cid,
                status="draft"
            )
            nodes.append(vdna_node)

        # Voice as child
        voice = char.get("voice", {})
        if voice:
            voice_node = make_envelope(
                id=f"{cid}.voice", type="voice", schema="voice@1.0",
                title=f"{char.get('name', '?')} Voice",
                summary=f"Tone: {voice.get('tone', '?')}, Language: {voice.get('language', '?')}",
                data=voice,
                parent=cid,
                status="draft"
            )
            nodes.append(voice_node)

    # Update characters category
    for n in nodes:
        if n["id"] == "CAT_CHARACTERS":
            n["children"] = char_children

    # --- L2: Environments ---
    env_children = []
    for env in bibles.get("environments", []):
        eid = env.get("id", "loc_??")
        env_node = make_envelope(
            id=eid, type="environment", schema="environment@1.0",
            title=env.get("title", "Unknown"),
            summary=f"{env.get('title', '?')}: {env.get('time_of_day', '?')}, {env.get('season', '?')}",
            data={
                "architecture": env.get("architecture", ""),
                "time_of_day": env.get("time_of_day", ""),
                "season": env.get("season", ""),
                "weather": env.get("weather", ""),
                "color_mood": env.get("color_mood", ""),
                "sound_ambience": env.get("sound_ambience", "")
            },
            parent="CAT_ENVIRONMENTS",
            children=[f"{eid}.lighting"] if env.get("lighting") else [],
            links=[{"rel": "palette", "to": "PAL_MAIN"}],
            provenance={
                "data.architecture": "inferred",
                "data.time_of_day": "explicit" if env.get("time_of_day") else "inferred"
            },
            status="approved" if env.get("approved", False) else "draft"
        )
        nodes.append(env_node)
        env_children.append(eid)

        # Lighting as child
        lighting = env.get("lighting", {})
        if lighting:
            lgt_node = make_envelope(
                id=f"{eid}.lighting", type="lighting", schema="lighting@1.0",
                title=f"{env.get('title', '?')} Lighting",
                summary=f"Key: {lighting.get('key', '?')[:50]}, Mood: {lighting.get('mood', '?')[:50]}",
                data=lighting,
                parent=eid,
                status="draft"
            )
            nodes.append(lgt_node)

    for n in nodes:
        if n["id"] == "CAT_ENVIRONMENTS":
            n["children"] = env_children

    # --- L2: Style / Palette ---
    style = bibles.get("style", {})
    palette_colors = style.get("color_palette", [])
    pal_node = make_envelope(
        id="PAL_MAIN", type="palette", schema="palette@1.0",
        title="Main Color Palette",
        summary=f"{len(palette_colors)} colors: {', '.join(c.get('name', '?') for c in palette_colors[:5])}",
        data={
            "colors": palette_colors,
            "art_style": style.get("art_style", ""),
            "render_style": style.get("render_style", ""),
            "grain_texture": style.get("grain_texture", ""),
            "mood_keywords": style.get("mood_keywords", [])
        },
        parent="CAT_STYLE",
        status="draft"
    )
    nodes.append(pal_node)

    for n in nodes:
        if n["id"] == "CAT_STYLE":
            n["children"] = ["PAL_MAIN"]

    # --- L2: Audio ---
    audio = bibles.get("audio", {})
    audio_node = make_envelope(
        id="SND_MAIN", type="sound", schema="sound@1.0",
        title="Main Audio Design",
        summary=f"Music: {audio.get('music_style', '?')[:50]}, Tempo: {audio.get('tempo', '?')}",
        data=audio,
        parent="CAT_AUDIO",
        status="draft"
    )
    nodes.append(audio_node)

    for n in nodes:
        if n["id"] == "CAT_AUDIO":
            n["children"] = ["SND_MAIN"]

    # --- L2-L3: Scenes and Shots ---
    shot_children = []
    scenes_map = {}
    for shot in project.get("shots", []):
        scene_num = shot.get("scene", 1)
        scene_id = f"sc{scene_num:02d}"
        shot_id = shot.get("id", f"{scene_id}_sh??")

        if scene_id not in scenes_map:
            scenes_map[scene_id] = {
                "id": scene_id,
                "type": "scene",
                "schema": "scene@1.0",
                "title": f"Scene {scene_num}",
                "summary": "",
                "parent": "CAT_SHOTS",
                "children": [],
                "order": scene_num,
                "links": [],
                "data": {"scene_number": scene_num},
                "provenance": {},
                "state": {"status": "draft", "locked": False, "stale": False},
                "meta": {"created_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()}
            }
            nodes.append(scenes_map[scene_id])

        scene = scenes_map[scene_id]
        scene["children"].append(shot_id)

        # Build shot links
        shot_links = []
        for cid in shot.get("character_ids", []):
            shot_links.append({"rel": "features", "to": cid})
        lid = shot.get("location_id")
        if lid:
            shot_links.append({"rel": "located_in", "to": lid})

        shot_node = make_envelope(
            id=shot_id, type="shot", schema="shot@1.0",
            title=shot_id,
            summary=shot.get("action", "")[:100],
            data={
                "action": shot.get("action", ""),
                "duration_sec": shot.get("duration_sec", 0),
                "camera": shot.get("camera", {}),
                "dialogue": shot.get("dialogue", []),
                "sfx": shot.get("sfx", []),
                "vfx_notes": shot.get("vfx_notes", "")
            },
            parent=scene_id,
            links=shot_links,
            provenance={
                "data.action": "explicit",
                "data.camera": "inferred",
                "data.duration_sec": "inferred"
            },
            status="approved" if shot.get("approved", False) else "draft"
        )
        nodes.append(shot_node)
        shot_children.append(scene_id)

    # Add scenes to shots category
    for n in nodes:
        if n["id"] == "CAT_SHOTS":
            n["children"] = list(scenes_map.keys())

    # --- Update project root children ---
    for n in nodes:
        if n["id"] == "project_root":
            n["children"] = [
                "CAT_CHARACTERS",
                "CAT_ENVIRONMENTS",
                "CAT_STYLE",
                "CAT_AUDIO",
                "CAT_SHOTS"
            ]

    # --- Save all nodes ---
    output_dir.mkdir(parents=True, exist_ok=True)
    for node in nodes:
        path = output_dir / f"{node['id']}.node.json"
        save_json(node, path)

    # --- Save index ---
    index = {
        "type": "index",
        "total_nodes": len(nodes),
        "nodes": {n["id"]: {"type": n["type"], "title": n["title"]} for n in nodes},
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "explode:legacy_adapter"
    }
    save_json(index, output_dir / "index.node.json")

    print(f"Exploded {len(nodes)} nodes → {output_dir}/")
    return len(nodes)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Convert legacy project.json to graph nodes")
    parser.add_argument("project_file", help="Path to legacy project.json")
    parser.add_argument("--output-dir", default="./nodes", help="Output directory for nodes")
    args = parser.parse_args()

    try:
        project = load_json(args.project_file)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

    count = explode(project, Path(args.output_dir))
    print(f"✅ {count} nodes created")


if __name__ == "__main__":
    main()
