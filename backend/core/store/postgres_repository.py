"""
postgres_repository.py — Postgres-backed node storage (JSONB).

Implements the same NodeRepository interface as FileRepository:
    exists / load / save / delete / scan_all / list_ids / count
plus manifest persistence (save_manifest / load_manifest).

Storage layout:
    avandai_nodes    (project_id, node_id, envelope JSONB, rev, updated_at)
    avandai_manifest (project_id, manifest JSONB, updated_at)

The envelope JSONB is the single source of truth; `rev` and `updated_at`
are denormalized columns for fast filtering/sorting.
"""

import json
import os
import threading
from datetime import datetime, timezone
from typing import Optional

import psycopg
from psycopg.rows import dict_row


DEFAULT_DSN = "postgresql://postgres:postgres@localhost:5432/app_db"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS avandai_nodes (
    project_id  TEXT NOT NULL,
    node_id     TEXT NOT NULL,
    envelope    JSONB NOT NULL,
    rev         INTEGER NOT NULL DEFAULT 0,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, node_id)
);
CREATE INDEX IF NOT EXISTS idx_avandai_nodes_project
    ON avandai_nodes (project_id);

CREATE TABLE IF NOT EXISTS avandai_manifest (
    project_id  TEXT PRIMARY KEY,
    manifest    JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


class PostgresRepository:
    """Postgres JSONB node repository. One row per node."""

    def __init__(self, dsn: str = None, project_id: str = "default"):
        self.dsn = dsn or os.environ.get("AVANDAI_DATABASE_URL", DEFAULT_DSN)
        self.project_id = project_id
        self._lock = threading.Lock()
        self._conn = psycopg.connect(self.dsn, row_factory=dict_row, autocommit=True)
        self._ensure_schema()

    # ----- internal -------------------------------------------------------

    def _ensure_schema(self):
        with self._conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)

    def close(self):
        with self._lock:
            if self._conn and not self._conn.closed:
                self._conn.close()

    # ----- NodeRepository interface ---------------------------------------

    def exists(self, node_id: str) -> bool:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM avandai_nodes WHERE project_id = %s AND node_id = %s",
                (self.project_id, node_id),
            )
            return cur.fetchone() is not None

    def load(self, node_id: str) -> Optional[dict]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT envelope FROM avandai_nodes WHERE project_id = %s AND node_id = %s",
                (self.project_id, node_id),
            )
            row = cur.fetchone()
            return row["envelope"] if row else None

    def save(self, node: dict) -> dict:
        """Upsert a node. Updates meta.updated_at. Returns saved node."""
        node_id = node["id"]
        node.setdefault("meta", {})["updated_at"] = datetime.now(timezone.utc).isoformat()
        envelope_json = json.dumps(node, ensure_ascii=False)
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO avandai_nodes (project_id, node_id, envelope, rev, updated_at)
                VALUES (%s, %s, %s::jsonb, %s, now())
                ON CONFLICT (project_id, node_id)
                DO UPDATE SET envelope = EXCLUDED.envelope,
                              rev = EXCLUDED.rev,
                              updated_at = now()
                """,
                (self.project_id, node_id, envelope_json, int(node.get("rev", 0))),
            )
        return node

    def delete(self, node_id: str) -> bool:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "DELETE FROM avandai_nodes WHERE project_id = %s AND node_id = %s",
                (self.project_id, node_id),
            )
            return cur.rowcount > 0

    def scan_all(self) -> list[dict]:
        """Load every envelope for this project, ordered by node_id."""
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT envelope FROM avandai_nodes WHERE project_id = %s ORDER BY node_id",
                (self.project_id,),
            )
            return [row["envelope"] for row in cur.fetchall()]

    def list_ids(self) -> list[str]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT node_id FROM avandai_nodes WHERE project_id = %s ORDER BY node_id",
                (self.project_id,),
            )
            return [row["node_id"] for row in cur.fetchall()]

    def count(self) -> int:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) AS n FROM avandai_nodes WHERE project_id = %s",
                (self.project_id,),
            )
            return cur.fetchone()["n"]

    # ----- Manifest persistence -------------------------------------------

    def save_manifest(self, manifest: dict) -> None:
        manifest_json = json.dumps(manifest, ensure_ascii=False)
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO avandai_manifest (project_id, manifest, updated_at)
                VALUES (%s, %s::jsonb, now())
                ON CONFLICT (project_id)
                DO UPDATE SET manifest = EXCLUDED.manifest, updated_at = now()
                """,
                (self.project_id, manifest_json),
            )

    def load_manifest(self) -> Optional[dict]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT manifest FROM avandai_manifest WHERE project_id = %s",
                (self.project_id,),
            )
            row = cur.fetchone()
            return row["manifest"] if row else None
