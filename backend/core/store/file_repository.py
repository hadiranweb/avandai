"""
file_repository.py — File-based node storage with atomic writes.

Each node = one .node.json file. Atomic write = temp file + rename.
Recursive scan for manifest rebuild.
"""

import json
import os
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional


class FileRepository:
    """File-based node repository. One .node.json per node."""

    def __init__(self, root_dir: str | Path):
        self.root = Path(root_dir)
        self.root.mkdir(parents=True, exist_ok=True)

    def _node_path(self, node_id: str) -> Path:
        return self.root / f"{node_id}.node.json"

    def exists(self, node_id: str) -> bool:
        return self._node_path(node_id).exists()

    def load(self, node_id: str) -> Optional[dict]:
        path = self._node_path(node_id)
        if not path.exists():
            return None
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def save(self, node: dict) -> dict:
        """Atomic save: write to temp, then rename. Returns saved node."""
        node_id = node["id"]
        path = self._node_path(node_id)
        path.parent.mkdir(parents=True, exist_ok=True)

        # Update timestamp
        node["meta"]["updated_at"] = datetime.now(timezone.utc).isoformat()

        # Atomic write: temp file + rename
        fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(node, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, str(path))
        except:
            os.unlink(tmp_path)
            raise

        return node

    def delete(self, node_id: str) -> bool:
        path = self._node_path(node_id)
        if path.exists():
            path.unlink()
            return True
        return False

    def scan_all(self) -> list[dict]:
        """Recursively find all .node.json files and load them."""
        nodes = []
        for path in sorted(self.root.rglob("*.node.json")):
            if path.name == "graph.manifest.json":
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    node = json.load(f)
                if isinstance(node, dict) and "id" in node and "type" in node:
                    nodes.append(node)
            except (json.JSONDecodeError, KeyError):
                continue
        return nodes

    def list_ids(self) -> list[str]:
        return [p.stem for p in self.root.rglob("*.node.json")
                if p.name != "graph.manifest.json"]

    def count(self) -> int:
        return len(self.list_ids())

    # ----- Manifest persistence (interface parity with PostgresRepository) -

    def save_manifest(self, manifest: dict) -> None:
        """Write graph.manifest.json under _index/ (deterministic bytes)."""
        from ..engine.manifest import manifest_bytes

        out_path = self.root / "_index" / "graph.manifest.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(manifest_bytes(manifest))

    def load_manifest(self) -> Optional[dict]:
        path = self.root / "_index" / "graph.manifest.json"
        if not path.exists():
            return None
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
