"""
postgres_repository.py — Postgres-backed node storage (JSONB).

Same interface as FileRepository. save_many() runs inside one transaction,
so a batch commit is all-or-nothing.

Tables (all prefixed avandai_):
    avandai_nodes     (project_id, node_id, envelope JSONB, rev, updated_at)
    avandai_manifest  (project_id, manifest JSONB, updated_at)
    avandai_meta      (project_id, name, doc JSONB, updated_at)
"""

import json
import os
import re
import threading
from datetime import datetime, timezone
from typing import Callable, Optional

import psycopg
from psycopg.rows import dict_row

from .canonical import canonical_bytes  # noqa: F401  (kept for parity)


DEFAULT_DSN = "postgresql://postgres:postgres@localhost:5432/app_db"
_META_NAME = re.compile(r"^[A-Za-z0-9_\-]+$")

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

CREATE TABLE IF NOT EXISTS avandai_meta (
    project_id  TEXT NOT NULL,
    name        TEXT NOT NULL,
    doc         JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, name)
);
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PostgresRepository:
    """Postgres JSONB node repository."""

    def __init__(self, dsn: str = None, project_id: str = "default",
                 clock: Optional[Callable[[], str]] = None):
        self.dsn = dsn or os.environ.get("AVANDAI_DATABASE_URL", DEFAULT_DSN)
        self.project_id = project_id
        self.clock: Callable[[], str] = clock or _utc_now_iso
        self._lock = threading.RLock()
        self._conn = psycopg.connect(self.dsn, row_factory=dict_row, autocommit=True)
        with self._conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)

    def close(self):
        with self._lock:
            if self._conn and not self._conn.closed:
                self._conn.close()

    # ----- reads ----------------------------------------------------------

    def exists(self, node_id: str) -> bool:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT 1 AS x FROM avandai_nodes WHERE project_id = %s AND node_id = %s",
                (self.project_id, node_id))
            return cur.fetchone() is not None

    def load(self, node_id: str) -> Optional[dict]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT envelope FROM avandai_nodes WHERE project_id = %s AND node_id = %s",
                (self.project_id, node_id))
            row = cur.fetchone()
            return row["envelope"] if row else None

    def scan_all(self) -> list[dict]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT envelope FROM avandai_nodes WHERE project_id = %s ORDER BY node_id",
                (self.project_id,))
            return [row["envelope"] for row in cur.fetchall()]

    def list_ids(self) -> list[str]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT node_id FROM avandai_nodes WHERE project_id = %s ORDER BY node_id",
                (self.project_id,))
            return [row["node_id"] for row in cur.fetchall()]

    def count(self) -> int:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) AS n FROM avandai_nodes WHERE project_id = %s",
                (self.project_id,))
            return cur.fetchone()["n"]

    # ----- writes ---------------------------------------------------------

    def save(self, node: dict, stamp: bool = True) -> dict:
        self.save_many([(node, stamp)])
        return node

    def save_many(self, items: list, meta: Optional[dict] = None) -> None:
        """Write nodes (and meta docs) in ONE transaction."""
        prepared = []
        for node, stamp in items:
            if stamp:
                node.setdefault("meta", {})["updated_at"] = self.clock()
            prepared.append(node)

        with self._lock:
            with self._conn.transaction():
                with self._conn.cursor() as cur:
                    for node in prepared:
                        cur.execute(
                            """
                            INSERT INTO avandai_nodes
                                (project_id, node_id, envelope, rev, updated_at)
                            VALUES (%s, %s, %s::jsonb, %s, %s::timestamptz)
                            ON CONFLICT (project_id, node_id)
                            DO UPDATE SET envelope = EXCLUDED.envelope,
                                          rev = EXCLUDED.rev,
                                          updated_at = EXCLUDED.updated_at
                            """,
                            (self.project_id, node["id"],
                             json.dumps(node, ensure_ascii=False),
                             int(node.get("rev", 0)),
                             node["meta"]["updated_at"]))
                    for name, doc in (meta or {}).items():
                        self._check_meta_name(name)
                        cur.execute(
                            """
                            INSERT INTO avandai_meta (project_id, name, doc, updated_at)
                            VALUES (%s, %s, %s::jsonb, now())
                            ON CONFLICT (project_id, name)
                            DO UPDATE SET doc = EXCLUDED.doc, updated_at = now()
                            """,
                            (self.project_id, name, json.dumps(doc, ensure_ascii=False)))

    def purge(self) -> None:
        """Remove this project completely: nodes, manifest and meta documents."""
        with psycopg.connect(self.dsn) as conn:
            for table in ("avandai_nodes", "avandai_manifest", "avandai_meta"):
                conn.execute(f"DELETE FROM {table} WHERE project_id = %s", (self.project_id,))

    def delete(self, node_id: str) -> bool:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "DELETE FROM avandai_nodes WHERE project_id = %s AND node_id = %s",
                (self.project_id, node_id))
            return cur.rowcount > 0

    # ----- meta documents -------------------------------------------------

    @staticmethod
    def _check_meta_name(name: str):
        if not _META_NAME.match(name):
            raise ValueError(f"invalid meta name: {name!r}")

    def load_meta(self, name: str) -> Optional[dict]:
        self._check_meta_name(name)
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT doc FROM avandai_meta WHERE project_id = %s AND name = %s",
                (self.project_id, name))
            row = cur.fetchone()
            return row["doc"] if row else None

    # ----- manifest persistence -------------------------------------------

    def save_manifest(self, manifest: dict) -> None:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO avandai_manifest (project_id, manifest, updated_at)
                VALUES (%s, %s::jsonb, now())
                ON CONFLICT (project_id)
                DO UPDATE SET manifest = EXCLUDED.manifest, updated_at = now()
                """,
                (self.project_id, json.dumps(manifest, ensure_ascii=False)))

    def load_manifest(self) -> Optional[dict]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT manifest FROM avandai_manifest WHERE project_id = %s",
                (self.project_id,))
            row = cur.fetchone()
            return row["manifest"] if row else None
