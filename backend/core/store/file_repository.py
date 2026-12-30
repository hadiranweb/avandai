"""
file_repository.py — File-based node storage.

Each node = one canonical *.node.json file. Writes are atomic per file
(temp file + os.replace). save_many() writes a whole set of nodes with
temp files first and renames them after all temps are written, so a
failure before the rename phase leaves storage untouched.

Clock is injectable (T3): repo.clock() supplies meta.updated_at, so tests
can use a fixed clock and get byte-identical output.
"""

import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from .canonical import canonical_bytes


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


_META_NAME = re.compile(r"^[A-Za-z0-9_\-]+$")


class FileRepository:
    """File-based node repository. One canonical .node.json per node."""

    def __init__(self, root_dir, clock: Optional[Callable[[], str]] = None):
        self.root = Path(root_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.clock: Callable[[], str] = clock or _utc_now_iso

    # ----- paths ----------------------------------------------------------

    def _node_path(self, node_id: str) -> Path:
        return self.root / f"{node_id}.node.json"

    def _meta_path(self, name: str) -> Path:
        if not _META_NAME.match(name):
            raise ValueError(f"invalid meta name: {name!r}")
        return self.root / "_index" / "meta" / f"{name}.json"

    # ----- reads ----------------------------------------------------------

    def exists(self, node_id: str) -> bool:
        return self._node_path(node_id).exists()

    def load(self, node_id: str) -> Optional[dict]:
        path = self._node_path(node_id)
        if not path.exists():
            return None
        import json
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def scan_all(self) -> list[dict]:
        import json
        nodes = []
        for path in sorted(self.root.rglob("*.node.json")):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    node = json.load(f)
                if isinstance(node, dict) and "id" in node and "type" in node:
                    nodes.append(node)
            except (json.JSONDecodeError, KeyError):
                continue
        return nodes

    def list_ids(self) -> list[str]:
        return sorted(p.name[: -len(".node.json")] for p in self.root.rglob("*.node.json"))

    def count(self) -> int:
        return len(self.list_ids())

    # ----- writes ---------------------------------------------------------

    def save(self, node: dict, stamp: bool = True) -> dict:
        """Atomic save of one node. stamp=False keeps meta.updated_at as-is."""
        self.save_many([(node, stamp)])
        return node

    def save_many(self, items: list, meta: Optional[dict] = None) -> None:
        """Atomically write several nodes (and optional meta documents).

        items: list of (node_dict, stamp_bool). Phase 1 writes every temp file;
        phase 2 renames them all. Any failure in phase 1 removes temps and
        leaves existing files untouched.
        """
        prepared = []  # (final_path, bytes)
        for node, stamp in items:
            if stamp:
                node.setdefault("meta", {})["updated_at"] = self.clock()
            prepared.append((self._node_path(node["id"]), canonical_bytes(node)))
        for name, doc in (meta or {}).items():
            prepared.append((self._meta_path(name), canonical_bytes(doc)))

        temps = []
        try:
            for path, data in prepared:
                path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                temps.append((tmp, path))
        except BaseException:
            for tmp, _ in temps:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            raise

        for tmp, path in temps:
            os.replace(tmp, path)

    def purge(self) -> None:
        """Remove this project's node files and _index documents."""
        import shutil
        for f in self.root.glob("*.node.json"):
            f.unlink()
        shutil.rmtree(self.root / "_index", ignore_errors=True)

    def delete(self, node_id: str) -> bool:
        path = self._node_path(node_id)
        if path.exists():
            path.unlink()
            return True
        return False

    # ----- meta documents (keymap, pending records) ------------------------

    def load_meta(self, name: str) -> Optional[dict]:
        import json
        path = self._meta_path(name)
        if not path.exists():
            return None
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    # ----- manifest persistence (interface parity with PostgresRepository) --

    def save_manifest(self, manifest: dict) -> None:
        from ..engine.manifest import manifest_bytes

        out_path = self.root / "_index" / "graph.manifest.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(manifest_bytes(manifest))

    def load_manifest(self) -> Optional[dict]:
        import json
        path = self.root / "_index" / "graph.manifest.json"
        if not path.exists():
            return None
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
