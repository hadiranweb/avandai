# T2 Report — Core Engine (PARDEKHAN-MVP-001)

## Scope (from directive)
NodeRepository (Postgres), patch_engine, rbac, locking, validator, manifest builder (deterministic), impact/stale BFS, events.

## Acceptance criteria

| Criterion | Result | Evidence |
|---|---|---|
| forbidden path rejected | PASS | `scenario_forbidden_path` (write-scope → 400, wrong agent → 403) on file + postgres |
| rev conflict returns 409 | PASS | `scenario_rev_conflict`; HTTP `test_api_status_codes` → 409 |
| locked node rejected | PASS | `scenario_locked_node` (locked and approved → 403) |
| id mutation rejected | PASS | `scenario_id_mutation` (engine guard with write-scope bypassed; pipeline → 400) |
| manifest byte-identical on rebuild | PASS | `scenario_manifest_byte_identical` (file bytes and stored Postgres manifest; input-order independent) |
| stale cascade correct | PASS | `scenario_stale_cascade`: direct (CHR) and transitive (SH01) marked stale; locked LCK skipped and not propagated through; changed node not stale; **stored** manifest consistent |

Test run output: `docs/T2_TEST_RUN.txt`.

## Files changed / added
- `backend/core/store/postgres_repository.py` (new): JSONB `avandai_nodes` + `avandai_manifest`, same interface as FileRepository, self-initializing schema.
- `backend/core/engine/commit_pipeline.py` (new): single write path. Order: RBAC → apply in memory → graph validation → If-Match rev → atomic save → reindex → stale propagation → reindex (if stale changed) → event. Also `change_status()` for lifecycle transitions.
- `backend/core/engine/patch_engine.py`: id-immutability guard.
- `backend/core/engine/manifest.py`: deterministic `generated_at` (max `meta.updated_at`), `manifest_bytes()` canonical serializer, `rebuild_manifest` uses repo `save_manifest` when available.
- `backend/core/store/file_repository.py`: `save_manifest` / `load_manifest` (parity with Postgres).
- `backend/core/api/routes/nodes.py`: `POST /api/nodes/{id}/patch` now goes through the pipeline (403/400/404/409).
- `backend/core/api/schemas.py`: `PatchRequest.expected_rev` (If-Match).
- `backend/core/api/dependencies.py`: shared `commit_pipeline` on AppContext.
- `backend/core/chat/tools.py`: `mark_node` and `commit_pending` routed through the pipeline (direct `repo.save` removed). `mark_node` keeps its original response contract.
- `backend/core/chat/chat_engine_v2.py`: `commit_all` routed through the pipeline (direct `repo.save` removed).
- `backend/tests/test_t2_engine.py` (new): 14 test entries; scenario tests run on both file and Postgres backends.
- `backend/requirements.txt`: `psycopg[binary]>=3.1.0`.

## Bugs found and fixed during T2
1. **Stored manifest lagged stale flags.** Reindex ran before stale propagation, so `graph.manifest.json` showed `stale=false` while the node was `stale=true`. Fixed with a second reindex when propagation changed anything. Covered by the stored-manifest assertion in the stale test.
2. **Three parallel commit paths.** API, `tools.commit_pending`, `chat_engine_v2.commit_all`, and `tools.mark_node` each wrote directly. All now use the pipeline. An architecture guard (`scenario_no_direct_writes_outside_pipeline`) fails on any `.save(` in `core/chat`, `core/api`, or `core/llm`. Mutation-checked: an injected `repo.save` is caught.
3. **Regression introduced and fixed:** `mark_node` changed its response shape (broke P2 and P4). The original contract is restored at the tool layer.

## Deviations and open items (need decision or follow-up)
1. **Pending-patch optimistic locking is not enforced.** Patches proposed in chat are committed with `expected_rev=None`. The rev should be captured at proposal time and checked at commit. Not done yet; proposed as the first T2 follow-up.
2. **Postgres is not the default store yet.** `PostgresRepository` is implemented and tested, but `AppContext` still uses `FileRepository`. Needs a config switch (for example `AVANDAI_STORE=postgres`). Decision needed on when to flip the default.
3. **`user` role cannot commit patches.** `RBAC.can_write("user", …)` is false, so the pipeline rejects user-initiated patches. The directive says the user can unlock and edit, so this is likely wrong, but it is a semantic question and was not decided silently.
4. **Status changes skip the locked/approved guard.** This preserves the existing behavior. Whether agents may change status of an approved node is a product question.
5. **Graph validation is referential only.** Parent, children, and link targets are checked. Registry rules (`allowed_links`, `allowed_children`) are not enforced in the pipeline yet. No agent can currently write `links`, so the risk is low.
6. **`generated_at` semantics changed.** It is now derived from node content, not wall-clock time, to make the manifest byte-identical. Manifests from before T2 will differ once.
7. **`chat_engine_v2.commit_all` has no direct behavioral test.** It is covered by the shared pipeline and the architecture guard, but there is no end-to-end session test for it yet.

## Dependencies
- Added `psycopg[binary]` (3.x), using the existing PostgreSQL 17 at localhost:5432 (database `app_db`, tables prefixed `avandai_`).
