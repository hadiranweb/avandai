# ADR-003: Postgres (JSONB) as Primary Store

## Status
Accepted

## Context
The system needs persistent storage for node envelopes, chat history, patch history, and LangGraph checkpoints. Options include file-based storage (*.node.json), SQLite, or PostgreSQL.

## Decision
**PostgreSQL (JSONB) is the single primary store** for the MVP.

- All node envelopes stored in `nodes` table with JSONB columns
- `*.node.json` files, Markdown views, and `.canvas` exports are **derived exports only** (for git, Obsidian, debugging)
- LangGraph checkpointer uses the same Postgres instance
- File-based storage is deprecated for MVP

## Rationale
1. **Atomic operations**: Postgres transactions ensure consistency across multiple nodes
2. **JSONB flexibility**: Schema-less `data` field with JSON Schema validation at application layer
3. **LangGraph integration**: Postgres checkpointer is production-ready
4. **Query capabilities**: SQL + JSONB functions enable complex queries (impact analysis, stale propagation)
5. **Scalability**: Postgres handles concurrent reads/writes better than file system
6. **Audit trail**: Patch history table enables full provenance tracking

## Consequences
- ✅ Atomic multi-node operations (patch + reindex + stale propagation)
- ✅ LangGraph checkpointing out-of-the-box
- ✅ Strong consistency guarantees
- ✅ Better concurrent access
- ❌ Requires Postgres setup (Docker Compose handles this)
- ❌ File exports are now derived, not source of truth
- ❌ Migration from file-based storage needed

## Schema (Minimal MVP)

```sql
-- Node envelopes
CREATE TABLE nodes (
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL,
  rev INTEGER NOT NULL DEFAULT 1,
  title TEXT NOT NULL,
  summary TEXT,
  parent TEXT REFERENCES nodes(id),
  children JSONB NOT NULL DEFAULT '[]',
  links JSONB NOT NULL DEFAULT '[]',
  data JSONB NOT NULL DEFAULT '{}',
  provenance JSONB NOT NULL DEFAULT '{}',
  state JSONB NOT NULL DEFAULT '{"status":"draft","locked":false,"stale":false}',
  meta JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ DEFAULT NOW(),
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Patch history (audit trail)
CREATE TABLE patch_history (
  id SERIAL PRIMARY KEY,
  node_id TEXT REFERENCES nodes(id),
  patch JSONB NOT NULL,
  actor TEXT NOT NULL,
  reason TEXT,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- LangGraph checkpoints (automatic via checkpointer)
-- chat_history, events, etc.
```

## Implementation
- `backend/core/store/postgres_repository.py` — NodeRepository implementation
- `backend/migrations/` — Alembic migrations
- `ops/docker-compose.yml` — Postgres service
- `backend/assets/*.node.json` — Derived exports (git-friendly)
