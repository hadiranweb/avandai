#!/usr/bin/env python3
"""
validate_graph.py — Deterministic validation of the production graph.

Checks:
1. Envelope schema compliance for every node
2. Per-type data schema compliance
3. Type registry constraints (parent/child/link rules)
4. Referential integrity (no orphan links)
5. No cycles in containment tree
6. ID uniqueness
7. Provenance paths exist in data

Usage:
    python validate_graph.py <project_root_dir>
    python validate_graph.py --single path/to/node.node.json

Exit codes:
    0 — valid
    1 — validation errors
    2 — file/parse errors
"""

import json
import sys
import re
from pathlib import Path
from collections import defaultdict

try:
    import jsonschema
    HAS_JSONSCHEMA = True
except ImportError:
    HAS_JSONSCHEMA = False

SCHEMA_DIR = Path(__file__).parent.parent / "assets" / "schemas"
REGISTRY_PATH = Path(__file__).parent.parent / "assets" / "type_registry.json"
ENVELOPE_SCHEMA_PATH = SCHEMA_DIR / "envelope.schema.json"


def load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def find_nodes(root_dir: Path) -> list[Path]:
    return sorted(root_dir.rglob("*.node.json"))


def load_registry() -> dict:
    return load_json(str(REGISTRY_PATH))


def load_envelope_schema() -> dict:
    if ENVELOPE_SCHEMA_PATH.exists():
        return load_json(str(ENVELOPE_SCHEMA_PATH))
    return None


def load_type_schema(type_name: str) -> dict | None:
    path = SCHEMA_DIR / f"{type_name}.schema.json"
    if path.exists():
        return load_json(str(path))
    return None


def validate_envelope(node: dict, schema: dict) -> list[str]:
    if not schema or not HAS_JSONSCHEMA:
        return []
    errors = []
    validator = jsonschema.Draft202012Validator(schema)
    for error in sorted(validator.iter_errors(node), key=lambda e: list(e.path)):
        path = ".".join(str(p) for p in error.path) if error.path else "(root)"
        errors.append(f"[{node.get('id', '?')}] Envelope at '{path}': {error.message}")
    return errors


def validate_data_schema(node: dict) -> list[str]:
    """Validate node.data against its per-type schema."""
    if not HAS_JSONSCHEMA:
        return []
    type_name = node.get("type")
    type_schema = load_type_schema(type_name)
    if not type_schema:
        return []  # No per-type schema, skip

    data = node.get("data", {})
    errors = []
    validator = jsonschema.Draft202012Validator(type_schema)
    for error in sorted(validator.iter_errors(data), key=lambda e: list(e.path)):
        path = "data." + ".".join(str(p) for p in error.path) if error.path else "data"
        errors.append(f"[{node.get('id', '?')}] Data at '{path}': {error.message}")
    return errors


def validate_type_registry(node: dict, registry: dict) -> list[str]:
    errors = []
    node_type = node.get("type")
    node_id = node.get("id", "?")
    types = registry.get("types", {})

    if node_type not in types:
        errors.append(f"[{node_id}] Unknown type: '{node_type}'")
        return errors

    type_def = types[node_type]

    # Check schema matches
    expected = type_def.get("schema", "")
    actual = node.get("schema", "")
    if actual and actual != expected:
        errors.append(f"[{node_id}] Schema mismatch: expected '{expected}', got '{actual}'")

    # Check link rels allowed
    allowed_links = type_def.get("allowed_links", {})
    for link in node.get("links", []):
        rel = link.get("rel", "")
        if allowed_links and rel not in allowed_links:
            errors.append(f"[{node_id}] Link '{rel}' not allowed for type '{node_type}'")

    return errors


def validate_graph(nodes: list[dict], registry: dict) -> list[str]:
    errors = []
    node_map = {n["id"]: n for n in nodes if "id" in n}
    types = registry.get("types", {})

    # 1. Parent references
    for node in nodes:
        pid = node.get("parent")
        if pid and pid not in node_map:
            errors.append(f"[{node['id']}] Parent '{pid}' not found")

    # 2. Children references
    for node in nodes:
        for cid in node.get("children", []):
            if cid not in node_map:
                errors.append(f"[{node['id']}] Child '{cid}' not found")

    # 3. Link references
    for node in nodes:
        for link in node.get("links", []):
            tid = link.get("to")
            if tid and tid not in node_map:
                errors.append(f"[{node['id']}] Link '{link.get('rel')}' -> '{tid}' not found")

    # 4. Parent type compatibility
    for node in nodes:
        pid = node.get("parent")
        if pid and pid in node_map:
            parent = node_map[pid]
            parent_type = parent.get("type")
            node_type = node.get("type")
            if parent_type in types:
                allowed_children = types[parent_type].get("allowed_children", [])
                if allowed_children and node_type not in allowed_children:
                    errors.append(
                        f"[{node['id']}] Type '{node_type}' not allowed as child of "
                        f"'{parent_type}' (parent: {pid})"
                    )

    # 5. Link target type compatibility
    for node in nodes:
        node_type = node.get("type")
        if node_type not in types:
            continue
        allowed_links = types[node_type].get("allowed_links", {})
        for link in node.get("links", []):
            rel = link.get("rel")
            tid = link.get("to")
            if rel not in allowed_links or not tid or tid not in node_map:
                continue
            target_type = node_map[tid].get("type")
            allowed_targets = allowed_links[rel]
            if allowed_targets and target_type not in allowed_targets:
                errors.append(
                    f"[{node['id']}] Link '{rel}' -> '{tid}' (type '{target_type}') "
                    f"not allowed. Allowed: {allowed_targets}"
                )

    # 6. Cycle detection
    def has_cycle(node_id, visited=None, stack=None):
        if visited is None: visited = set()
        if stack is None: stack = set()
        if node_id in stack: return True
        if node_id in visited: return False
        visited.add(node_id)
        stack.add(node_id)
        node = node_map.get(node_id)
        if node:
            for cid in node.get("children", []):
                if has_cycle(cid, visited, stack):
                    return True
        stack.remove(node_id)
        return False

    for node in nodes:
        if has_cycle(node["id"]):
            errors.append(f"[{node['id']}] Cycle in containment tree")
            break

    # 7. ID uniqueness
    ids = [n["id"] for n in nodes if "id" in n]
    dupes = [item for item, count in defaultdict(int, {i: ids.count(i) for i in ids}).items() if count > 1]
    for d in dupes:
        errors.append(f"Duplicate ID: '{d}'")

    # 8. Root check
    roots = [n for n in nodes if n.get("parent") is None]
    if len(roots) == 0:
        errors.append("No root node")
    elif len(roots) > 1:
        errors.append(f"Multiple roots: {[r['id'] for r in roots]}")

    return errors


def validate_provenance(node: dict) -> list[str]:
    """Check provenance paths exist in data."""
    errors = []
    provenance = node.get("provenance", {})
    data = node.get("data", {})

    def path_exists(obj, path):
        # Strip 'data.' prefix if present (provenance keys often include it)
        if path.startswith("data."):
            path = path[5:]
        parts = path.replace("]", "").replace("[", ".").split(".")
        current = obj
        for part in parts:
            if part.isdigit():
                part = int(part)
            try:
                current = current[part]
            except (KeyError, IndexError, TypeError):
                return False
        return True

    for field_path in provenance:
        if not path_exists(data, field_path):
            errors.append(f"[{node['id']}] Provenance path '{field_path}' not in data")

    return errors


def validate_state_machine(node: dict) -> list[str]:
    """Check state.status is valid."""
    errors = []
    valid_states = ["draft", "inferred", "in_review", "approved", "locked"]
    status = node.get("state", {}).get("status", "")
    if status and status not in valid_states:
        errors.append(f"[{node['id']}] Invalid state.status: '{status}'")
    return errors


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Validate production graph")
    parser.add_argument("root_dir", nargs="?", help="Project root directory")
    parser.add_argument("--single", help="Validate single node file")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()

    registry = load_registry()
    envelope_schema = load_envelope_schema()

    errors = []
    warnings = []

    if args.single:
        try:
            node = load_json(args.single)
        except (FileNotFoundError, json.JSONDecodeError) as e:
            print(f"ERROR: {e}", file=sys.stderr)
            sys.exit(2)

        if not isinstance(node, dict) or "id" not in node:
            print(f"ERROR: Not a valid node file", file=sys.stderr)
            sys.exit(2)

        errors.extend(validate_envelope(node, envelope_schema))
        errors.extend(validate_data_schema(node))
        errors.extend(validate_type_registry(node, registry))
        errors.extend(validate_provenance(node))
        errors.extend(validate_state_machine(node))

    elif args.root_dir:
        root = Path(args.root_dir)
        node_files = find_nodes(root)
        if not node_files:
            print(f"ERROR: No .node.json files found under {root}", file=sys.stderr)
            sys.exit(2)

        nodes = []
        for nf in node_files:
            try:
                node = load_json(str(nf))
                if isinstance(node, dict) and "id" in node:
                    nodes.append(node)
            except json.JSONDecodeError:
                pass

        for node in nodes:
            errors.extend(validate_envelope(node, envelope_schema))
            errors.extend(validate_data_schema(node))
            errors.extend(validate_type_registry(node, registry))
            errors.extend(validate_provenance(node))
            errors.extend(validate_state_machine(node))

        errors.extend(validate_graph(nodes, registry))

        stale = [n for n in nodes if n.get("state", {}).get("stale")]
        if stale:
            warnings.append(f"{len(stale)} stale node(s)")

    else:
        parser.print_help()
        sys.exit(2)

    print(f"Validation: {args.single or args.root_dir}")
    print(f"  Errors:   {len(errors)}")
    print(f"  Warnings: {len(warnings)}")

    if errors:
        print("\nERRORS:")
        for e in errors:
            print(f"  ❌ {e}")
    if warnings:
        print("\nWARNINGS:")
        for w in warnings:
            print(f"  ⚠️  {w}")

    if args.strict and warnings:
        sys.exit(1)
    if errors:
        sys.exit(1)
    else:
        print("\n✅ VALID")
        sys.exit(0)


if __name__ == "__main__":
    main()
