"""
patch_engine.py — RFC 6902 JSON Patch application with type-scoped write limits.

Patches are validated against:
1. JSON Schema of the node
2. Type registry write_scope
3. Envelope structure preservation
"""

import copy
import jsonschema
from typing import Optional


def resolve_pointer(doc: dict, pointer: str):
    """Resolve a JSON Pointer (RFC 6901) against a document."""
    if pointer == "" or pointer == "/":
        return doc
    parts = pointer.strip("/").split("/")
    current = doc
    for part in parts:
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list):
            if part == "-":
                return current
            current = current[int(part)]
        else:
            current = current[part]
    return current


def set_pointer(doc: dict, pointer: str, value):
    """Set a value at a JSON Pointer path."""
    if pointer == "" or pointer == "/":
        return value
    parts = pointer.strip("/").split("/")
    current = doc
    for i, part in enumerate(parts[:-1]):
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list):
            current = current[int(part)]
        else:
            current = current[part]
    last = parts[-1].replace("~1", "/").replace("~0", "~")
    if isinstance(current, list):
        if last == "-":
            current.append(value)
        else:
            current[int(last)] = value
    else:
        current[last] = value
    return doc


def remove_pointer(doc: dict, pointer: str):
    """Remove a value at a JSON Pointer path."""
    parts = pointer.strip("/").split("/")
    current = doc
    for part in parts[:-1]:
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list):
            current = current[int(part)]
        else:
            current = current[part]
    last = parts[-1].replace("~1", "/").replace("~0", "~")
    if isinstance(current, list):
        del current[int(last)]
    else:
        del current[last]
    return doc


def apply_patch(doc: dict, patch: list[dict]) -> dict:
    """Apply a list of JSON Patch operations. Returns new doc."""
    result = copy.deepcopy(doc)
    for op in patch:
        op_type = op.get("op")
        path = op.get("path", "")

        if op_type == "add" or op_type == "replace":
            set_pointer(result, path, op.get("value"))
        elif op_type == "remove":
            remove_pointer(result, path)
        elif op_type == "move":
            value = resolve_pointer(result, op.get("from", ""))
            remove_pointer(result, op.get("from", ""))
            set_pointer(result, path, value)
        elif op_type == "copy":
            value = resolve_pointer(result, op.get("from", ""))
            set_pointer(result, path, copy.deepcopy(value))
        elif op_type == "test":
            current = resolve_pointer(result, path)
            if current != op.get("value"):
                raise ValueError(f"Test failed at '{path}': expected {op.get('value')}, got {current}")
        else:
            raise ValueError(f"Unknown op: {op_type}")

    return result


def validate_write_scope(patch: list[dict], write_scope: list[str]) -> list[str]:
    """Check that all patch paths are within the allowed write scope.
    Returns list of violations (empty = all allowed)."""
    # If write_scope is empty, allow everything (no restrictions)
    if not write_scope:
        return []
    
    violations = []
    for op in patch:
        path = op.get("path", "")
        # Normalize path
        if path.startswith("/"):
            path = path[1:]

        allowed = False
        for scope_path in write_scope:
            sp = scope_path.lstrip("/")
            # Exact match or prefix match
            if path == sp or path.startswith(sp + "/") or path.startswith(sp + "["):
                allowed = True
                break

        if not allowed:
            violations.append(f"Path '{path}' outside write scope {write_scope}")

    return violations


class PatchEngine:
    """Applies and validates patches against nodes."""

    def __init__(self, type_registry: dict, envelope_schema: dict, type_schemas: dict):
        self.registry = type_registry
        self.envelope_schema = envelope_schema
        self.type_schemas = type_schemas

    def validate_node(self, node: dict) -> None:
        """Envelope + per-type data schema validation. Raises ValueError."""
        if self.envelope_schema:
            validator = jsonschema.Draft202012Validator(self.envelope_schema)
            errors = list(validator.iter_errors(node))
            if errors:
                msgs = [f"{'/'.join(str(p) for p in e.path)}: {e.message}" for e in errors[:5]]
                raise ValueError(f"Envelope validation failed: {msgs}")
        type_schema = self.type_schemas.get(node.get("type", ""))
        if type_schema:
            validator = jsonschema.Draft202012Validator(type_schema)
            errors = list(validator.iter_errors(node.get("data", {})))
            if errors:
                msgs = [f"data.{'.'.join(str(p) for p in e.path)}: {e.message}" for e in errors[:5]]
                raise ValueError(f"Data validation failed: {msgs}")

    def apply_and_validate(self, node: dict, patch: list[dict], agent_type: str = None) -> dict:
        """Apply patch and validate. Returns new node or raises ValueError."""
        node_type = node.get("type", "")
        type_def = self.registry.get("types", {}).get(node_type, {})
        write_scope = type_def.get("write_scope", [])

        # 1. Check write scope
        if write_scope and agent_type and agent_type != "user":
            violations = validate_write_scope(patch, write_scope)
            if violations:
                raise ValueError(f"Write scope violations: {violations}")

        # 2. Apply patch
        new_node = apply_patch(node, patch)

        # 2b. Identity guard: 'id' is immutable — any patch that changes it
        # (including whole-document replace) is rejected.
        if new_node.get("id") != node.get("id"):
            raise ValueError(
                f"ID mutation rejected: node id is immutable "
                f"('{node.get('id')}' -> '{new_node.get('id')}')"
            )

        # 3. Validate envelope
        if self.envelope_schema:
            validator = jsonschema.Draft202012Validator(self.envelope_schema)
            errors = list(validator.iter_errors(new_node))
            if errors:
                msgs = [f"{'/'.join(str(p) for p in e.path)}: {e.message}" for e in errors[:5]]
                raise ValueError(f"Envelope validation failed: {msgs}")

        # 4. Validate type data schema
        type_schema = self.type_schemas.get(node_type)
        if type_schema:
            validator = jsonschema.Draft202012Validator(type_schema)
            errors = list(validator.iter_errors(new_node.get("data", {})))
            if errors:
                msgs = [f"data.{'.'.join(str(p) for p in e.path)}: {e.message}" for e in errors[:5]]
                raise ValueError(f"Data validation failed: {msgs}")

        # 5. Increment rev
        new_node["rev"] = node.get("rev", 0) + 1

        return new_node
