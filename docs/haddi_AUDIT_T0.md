# haddi-MVP-001 — Step 0 Audit Report

**Date**: 2026-08-30  
**Mode**: Read-only, no code changes  

---

## 1. Python Inventory (graph-core)

### Core Modules

| Module | File | Lines | Description |
|--------|------|-------|-------------|
| **store** | `core/store/file_repository.py` | 84 | File-based node storage (*.node.json) |
| **engine/patch** | `core/engine/patch_engine.py` | 172 | RFC 6902 JSON Patch + write scope |
| **engine/rbac** | `core/engine/rbac.py` | 59 | Role-based access control |
| **engine/locking** | `core/engine/locking.py` | 25 | Optimistic locking (rev check) |
| **engine/manifest** | `core/engine/manifest.py` | 105 | Deterministic manifest builder |
| **engine/impact** | `core/engine/impact.py` | 121 | BFS stale propagation |
| **engine/events** | `core/engine/events.py` | 59 | Event bus for SSE |
| **chat/engine** | `core/chat/chat_engine.py` | 383 | LangGraph StateGraph (v1) |
| **chat/engine_v2** | `core/chat/chat_engine_v2.py` | 387 | Full LLM integration (linear, no LangGraph) |
| **chat/context** | `core/chat/context_builder.py` | 148 | Scoped context builder |
| **chat/tools** | `core/chat/tools.py` | 487 | 6 scoped tools |
| **chat/router** | `core/chat/agent_router.py` | 97 | node_type → agent_type mapping |
| **chat/session** | `core/chat/session.py` | 314 | Multi-turn session manager |
| **llm/provider** | `core/llm/provider.py` | 271 | Anthropic + Mock providers |
| **llm/tool_parser** | `core/llm/tool_parser.py` | 227 | Tool call parser + executor |

### API Layer

| File | Lines | Endpoints |
|------|-------|-----------|
| `core/api/app.py` | 112 | App factory, CORS, routers |
| `core/api/dependencies.py` | 123 | DI context |
| `core/api/schemas.py` | 173 | Pydantic models |
| `core/api/routes/chat.py` | 94 | POST /chat, GET sessions, DELETE, discard |
| `core/api/routes/nodes.py` | 146 | GET/PATCH /nodes, POST patch |
| `core/api/routes/manifest.py` | 125 | GET /manifest, POST /validate, GET /types |
| `core/api/routes/events.py` | 99 | GET /events, GET /events/stream (SSE) |

### Assets

- `assets/type_registry.json` — 20 node types
- `assets/schemas/` — 11 JSON schemas (character, environment, lighting, etc.)
- `assets/prompts/` — 4 persona files (base, character_designer, environment_designer, lighting_designer, shot_designer)

### Test Samples
- `test_samples/` — 23 *.node.json files

### Tests
| File | Tests | Status |
|------|-------|--------|
| `tests/test_core.py` | 10 | ✅ ALL GREEN |
| `tests/test_p2_chat.py` | 6 | ✅ ALL GREEN |
| `tests/test_p3_llm.py` | 8 | ✅ ALL GREEN |
| `tests/test_p4_api.py` | 7 | ✅ ALL GREEN |
| **Total** | **31** | **✅ 31/31 PASSING** |

### Storage
- **File-based**: `*.node.json` files in `test_samples/`
- **NO Postgres** usage in Python backend
- `FileRepository` class is the only storage implementation

---

## 2. TypeScript Inventory (haddi)

### Backend Logic in TS (VIOLATES directive)

| File | Lines | What it does | Should be in Python? |
|------|-------|--------------|---------------------|
| `src/lib/haddi/agent.ts` | 366 | Scoped agent, personas, intent detection (regex), patch planner | **YES — delete from TS** |
| `src/lib/haddi/store.ts` | 490 | PostgreSQL CRUD, atomicPatch, reindex, invalidate | **YES — port to Python** |
| `src/lib/haddi/graph.ts` | 246 | buildScopedContext, token estimation | **YES — exists in Python** |
| `src/lib/haddi/pipeline.ts` | 529 | Scenario breakdown (script → nodes) | **YES — breakdown_graph in Python** |
| `src/lib/haddi/generate.ts` | 442 | Generation adapter, dispatch, ledger | **OUT of MVP scope — delete** |
| `src/lib/haddi/ingest.ts` | 214 | File ingest, SHA-256, PDF/DOCX parser | **OUT of MVP scope — delete** |
| `src/lib/haddi/types.ts` | 482 | 18 NodeType enum, NODE_META, status/provenance | **YES — port to shared schema** |
| `src/lib/haddi/bootstrap.ts` | 198 | Seed data for prj_aurora | **Port to Python fixtures** |

### Next.js API Routes (VIOLATES directive — should be Vite SPA + Python backend)

| File | Lines | What it does |
|------|-------|--------------|
| `src/app/api/haddi/projects/route.ts` | 120 | Project CRUD + intake + breakdown |
| `src/app/api/haddi/[pid]/nodes/[nid]/route.ts` | 85 | Node GET/PATCH with If-Match |
| `src/app/api/haddi/[pid]/nodes/[nid]/chat/route.ts` | 56 | Scoped chat (calls agent.ts) |
| `src/app/api/haddi/[pid]/nodes/[nid]/dispatch/route.ts` | 72 | Generation dispatch (OUT of MVP) |
| `src/app/api/haddi/[pid]/manifest/route.ts` | 14 | Manifest GET |
| `src/app/api/haddi/[pid]/actions/route.ts` | 75 | Validate, compile, batch dispatch |
| `src/app/api/haddi/[pid]/activity/route.ts` | 29 | Events + ledger + documents |
| `src/app/api/haddi/[pid]/stream/route.ts` | 87 | SSE activity stream |
| `src/app/api/haddi/[pid]/export/[fmt]/route.ts` | 58 | Canvas/manifest/envelopes export |
| `src/app/api/haddi/[pid]/nodes/route.ts` | 47 | List all nodes |
| `src/app/api/health/route.ts` | 13 | Health check |

### UI Components (KEEP — good foundation)

| File | Lines | What it does |
|------|-------|--------------|
| `src/components/Workspace.tsx` | 418 | Main layout: header, pipeline rail, 3-column grid |
| `src/components/canvas/FlowCanvas.tsx` | 269 | React Flow micro canvas with semantic zoom |
| `src/components/MacroGraph.tsx` | 272 | Cytoscape macro view (OUT — directive excludes Cytoscape) |
| `src/components/NodeInspector.tsx` | 305 | Node detail panel with forms |
| `src/components/ScopedChat.tsx` | 207 | Scoped chat interface |
| `src/components/Panels.tsx` | 469 | Graph, Ledger, OutlineTree panels |
| `src/components/nodes/cards.tsx` | 234 | Custom React Flow node cards |
| `src/components/ui.tsx` | 176 | Shared UI primitives |
| `src/components/Fallback.tsx` | 35 | Loading fallback |

### State Management (KEEP)

| File | Lines | What it does |
|------|-------|--------------|
| `src/store/graphStore.ts` | 328 | Zustand store: manifest, focus, select, patch |
| `src/store/chatStore.ts` | 115 | Zustand store: chat messages |

### DB Schema (REPLACE — will be generated from Python OpenAPI)

| File | Lines | What it does |
|------|-------|--------------|
| `src/db/schema.ts` | 147 | Drizzle ORM Postgres schema |
| `src/db/index.ts` | 24 | DB connection pool |

---

## 3. Duplicated Capabilities — Which Side Wins

| Capability | Python (graph-core) | TypeScript (haddi) | Winner | Action |
|-----------|---------------------|-------------------|--------|--------|
| **Agent loop** | `chat_engine.py` (LangGraph StateGraph) | `agent.ts` (linear + regex intent) | **Python** | Delete TS agent.ts |
| **Node repository** | `file_repository.py` (file-based) | `store.ts` (Postgres) | **Python** → rewrite with Postgres | Port Postgres to Python |
| **Patch engine** | `patch_engine.py` (RFC 6902) | `store.ts` atomicPatch() | **Python** | Keep Python |
| **RBAC** | `rbac.py` | None (implicit in agent.ts) | **Python** | Keep Python |
| **Locking** | `locking.py` (rev check) | `store.ts` (If-Match) | **Python** | Keep Python |
| **Manifest builder** | `manifest.py` | `store.ts` reindex() | **Python** | Keep Python |
| **Impact/stale** | `impact.py` (BFS) | `store.ts` invalidateDependents() | **Python** | Keep Python |
| **Context builder** | `context_builder.py` | `graph.ts` buildScopedContext() | **Python** | Keep Python |
| **Type registry** | `type_registry.json` (20 types) | `types.ts` (18 types + NODE_META) | **Python** | Reconcile types |
| **JSON Schemas** | `assets/schemas/*.json` (11) | None | **Python** | Keep Python |
| **Personas** | `assets/prompts/*.md` (4 files) | `agent.ts` PERSONAS (10 entries) | **Python** | Port TS personas to .md |
| **Scoped tools** | `tools.py` (6 tools) | `agent.ts` propose() | **Python** | Keep Python |
| **LLM Provider** | `provider.py` (Anthropic + Mock) | `agent.ts` llmReply() | **Python** | Keep Python |
| **Tool parser** | `tool_parser.py` | None (inline in agent.ts) | **Python** | Keep Python |
| **Breakdown** | None (not implemented) | `pipeline.ts` (529 lines) | **Python** | Implement breakdown_graph |
| **Generation** | None (OUT of MVP) | `generate.ts` (442 lines) | **DELETE** | Out of MVP scope |
| **Ingest** | None (OUT of MVP) | `ingest.ts` (214 lines) | **DELETE** | Out of MVP scope |
| **UI** | None | `components/` (2,385 lines) | **TypeScript** | Keep + adapt |
| **i18n** | None | `lib/i18n.ts` | **TypeScript** | Keep |
| **React Flow** | None | `FlowCanvas.tsx` | **TypeScript** | Keep |
| **Zustand stores** | None | `graphStore.ts`, `chatStore.ts` | **TypeScript** | Keep + adapt |

---

## 4. Missing Modules (P4 layer)

### Core Engine (exist in Python, need Postgres migration)

| Module | Status | Gap |
|--------|--------|-----|
| NodeRepository | ✅ File-based | ❌ Needs Postgres rewrite |
| patch_engine | ✅ Working | Needs Postgres integration |
| rbac | ✅ Working | No changes needed |
| locking | ✅ Working | Needs Postgres If-Match |
| validator | ✅ Schema validation | Needs graph validation (type_registry) |
| manifest builder | ✅ Deterministic | Needs Postgres read |
| impact/stale | ✅ BFS | No changes needed |
| events | ✅ Event bus | Needs Postgres persistence |

### LangGraph Graphs (partially exist)

| Graph | Status | Gap |
|-------|--------|-----|
| `scoped_chat_graph` | ✅ v1 exists (StateGraph) | ❌ Missing: validate_patches node, await_accept interrupt, Postgres checkpointer |
| `breakdown_graph` | ❌ NOT implemented | ❌ pipeline.ts has the logic in TS; needs Python implementation |

### API Endpoints (gap analysis)

| Directive Endpoint | Python Status | Action |
|-------------------|---------------|--------|
| `GET /healthz` | ⚠️ Has `/health` | Rename |
| `POST /api/projects` | ⚠️ Has project creation | Adapt |
| `POST /api/projects/{pid}/inputs` | ❌ Missing | Implement (text input) |
| `POST /api/projects/{pid}/breakdown` | ❌ Missing | Implement (needs breakdown_graph) |
| `GET /api/projects/{pid}/manifest` | ✅ Exists | Keep |
| `GET /api/nodes/{id}?depth=1` | ✅ Exists | Add depth param |
| `GET /api/nodes/{id}/path` | ❌ Missing | Implement (breadcrumb) |
| `PATCH /api/nodes/{id}` (If-Match) | ✅ Exists | Keep |
| `POST /api/nodes/{id}/approve` | ❌ Missing | Implement |
| `POST /api/nodes/{id}/lock` | ❌ Missing | Implement |
| `POST /api/nodes/{id}/unlock` | ❌ Missing | Implement |
| `POST /api/nodes/{id}/chat` (SSE) | ✅ Has chat | Add SSE streaming |
| `POST /api/patches/{patch_id}/accept` | ❌ Missing | Implement (pending patches) |
| `POST /api/patches/{patch_id}/reject` | ❌ Missing | Implement |
| `GET /api/graph/impact/{id}` | ⚠️ Impact exists internally | Expose as endpoint |
| `GET /api/events` (SSE) | ✅ Exists | Keep |

**Missing**: 8 endpoints need implementation

---

## 5. Storage Analysis

### Current State

| Side | Storage | Details |
|------|---------|---------|
| **Python** | File-based | `*.node.json` files, `FileRepository` class |
| **haddi TS** | PostgreSQL | Drizzle ORM, tables: haddi_legacy_nodes, haddi_legacy_projects, haddi_legacy_runs, haddi_legacy_chat_messages, haddi_legacy_documents, haddi_legacy_events, haddi_legacy_manifests |

### Directive Requirement
> "Postgres (JSONB) is the single primary store in the MVP, behind a NodeRepository interface"

### Action Required
1. **Install psycopg/asyncpg** in Python backend
2. **Rewrite FileRepository** → `PostgresNodeRepository` implementing same interface
3. **Migrate haddi Postgres schema** to match directive envelope (add locked, stale_reason, schema, meta columns)
4. **Add LangGraph checkpoint tables** to same DB
5. **Add patch_history table** for audit trail
6. **Keep file exports** as derived (git/Obsidian/debug only)

### Postgres Schema Gap (haddi_legacy_nodes vs directive envelope)

| Directive Field | DB Column | Status |
|----------------|-----------|--------|
| id | node_id | ✅ |
| type | type | ✅ |
| schema | — | ❌ MISSING |
| rev | rev | ✅ |
| title | label | ⚠️ naming |
| summary | summary | ✅ |
| parent | parent | ✅ |
| children (ordered) | children (jsonb) | ⚠️ not validated ordered |
| links [{rel,to}] | links (jsonb) | ⚠️ structure differs |
| data | data (jsonb) | ✅ |
| provenance | provenance (jsonb) | ✅ |
| state.status | status | ✅ |
| state.locked | — | ❌ MISSING |
| state.stale | (via status) | ⚠️ implicit |
| state.stale_reason | — | ❌ MISSING |
| meta | ui (jsonb) | ⚠️ different |

**Conclusion**: Schema CAN hold the envelope with minor ALTER TABLE additions. No need for a second store.

---

## 6. Test Results

### Python Tests
```
P1 Core Engine:     10/10 ✅ ALL GREEN
P2 Scoped Chat:      6/6  ✅ ALL GREEN
P3 LLM Integration:  8/8  ✅ ALL GREEN
P4 API Layer:        7/7  ✅ ALL GREEN
─────────────────────────────────────────
Total:              31/31 ✅ ALL GREEN
```

### Frontend Tests
```
haddi: No test files found (only node_modules tests)
Status: ❌ NO TESTS
```

---

## 7. Gap List — Ordered by Risk

### HIGH RISK (blocks MVP)

| # | Gap | Risk | Why |
|---|-----|------|-----|
| 1 | **Python uses files, directive requires Postgres** | 🔴 Critical | Entire storage layer needs rewrite |
| 2 | **LangGraph scoped_chat_graph incomplete** | 🔴 Critical | Missing validate_patches, await_accept interrupt, Postgres checkpointer |
| 3 | **breakdown_graph NOT implemented in Python** | 🔴 Critical | Core MVP feature (script → nodes) |
| 4 | **8 API endpoints missing** | 🔴 Critical | approve, lock, unlock, patch accept/reject, impact, inputs, breakdown |
| 5 | **No pending patch workflow** | 🔴 Critical | Directive requires "Pending patch → diff view → accept/reject" |
| 6 | **Frontend has NO tests** | 🔴 Critical | No CI safety net |
| 7 | **TypeScript agent logic must be deleted** | 🟠 High | Violates "one implementation per capability" |

### MEDIUM RISK (quality issues)

| # | Gap | Risk | Why |
|---|-----|------|-----|
| 8 | **Postgres schema needs ALTER** | 🟠 Medium | Missing locked, stale_reason, schema, meta columns |
| 9 | **Type registry mismatch** (20 Python vs 18 TS) | 🟠 Medium | Different types: Python has beat/facet/zone/vfx, TS has timeline_assembly/generation_run |
| 10 | **Only 4 Python personas vs 10 TS personas** | 🟠 Medium | Need to port 6 more personas |
| 11 | **No SSE streaming for chat** | 🟠 Medium | Chat endpoint returns JSON, directive requires SSE |
| 12 | **No Docker Compose** | 🟠 Medium | Directive requires one-command deployment |
| 13 | **No generated TS API client** | 🟠 Medium | Directive requires openapi-typescript |

### LOW RISK (nice-to-have)

| # | Gap | Risk | Why |
|---|-----|------|-----|
| 14 | **haddi uses Next.js, directive requires Vite SPA** | 🟡 Low | Needs migration but UI components are reusable |
| 15 | **No Obsidian/canvas export** | 🟡 Low | MVP scope includes it but it's last |
| 16 | **No Playwright E2E tests** | 🟡 Low | T8 task |
| 17 | **Cytoscape in haddi (excluded by directive)** | 🟡 Low | Delete MacroGraph.tsx |

---

## 8. Commit Pipeline Compliance

### Directive Required Order:
```
RBAC → apply patch in memory → JSON Schema validation → graph validation
→ If-Match rev check → atomic write → reindex manifest → impact/stale → emit event
```

### Current Python Implementation:
```
1. Load node from file
2. RBAC check (write_scope)
3. Apply patch in memory
4. Schema validation (jsonschema)
5. Rev check (locking)
6. Write to file (atomic)
7. Emit event
```

### Missing:
- ❌ Graph validation (type_registry cross-node)
- ❌ Manifest reindex after write
- ❌ Impact/stale propagation after write
- ❌ Postgres atomic write (currently file-based)

---

## 9. LangGraph Compliance

### Directive Required:
```
State: [project_id, focus_node_id, messages, context, pending_patches, validation_errors, retries, result]
Flow: build_context → route_persona → agent(LLM + tools) ↔ tools loop → validate_patches (retry≤3) → await_accept (interrupt) → commit → reindex_and_stale → END
Tools: get_node, propose_patch, create_child, add_link, list_impacted, ask_user
```

### Current Python (chat_engine.py):
```
State: ChatState (simplified)
Flow: init → decide → use_tool ↔ observe → decide (conditional)
Missing: validate_patches node, await_accept interrupt, Postgres checkpointer
```

### Current Python (chat_engine_v2.py):
```
NOT using LangGraph (linear flow with manual tool loop)
Missing: All LangGraph structure
```

---

## 10. Recommendations for T1 (Next Task)

Based on this audit, the recommended order for T1 (Contracts):

1. **Finalize envelope schema** — reconcile directive fields with existing types
2. **Reconcile type_registry.json** — merge Python 20 types + TS 18 types into one canonical set
3. **Update JSON schemas** for all canonical types
4. **ID conventions** — implement CHR_01, ENV_01, SC01_SH03 patterns
5. **Status machine** — draft → inferred → in_review → approved → locked
6. **Write ADR-001, ADR-002, ADR-003**

---

## STOP

**Audit delivered. Waiting for explicit user confirmation before proceeding to T1.**
