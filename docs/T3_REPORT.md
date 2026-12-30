# T3 Report — breakdown_graph (haddi-MVP-001 / haddi)

Status: **implemented, Layer 1 green (30/30 = 15 scenarios × 2 backends). Committed (`135b1c5`, `89827fb`) and pushed to origin (via `0d1390c`, `bcf237f`). Cleanup pass applied (see "Cleanup pass"). Waiting for user confirmation.**

User decisions received: (1) AppContext defaults to Postgres (D9, done). (2) Locked dependents become conflict items only, not stale flags (D7, confirmed). (3) Sample: keep it as an ordinary project loaded through the app's own pipeline, and make it removable (`purge`). It must not become a hard-wired default (see D1).
Test output: `docs/T3_TEST_RUN.txt` (all six suites plus `validate_contracts.py`, exit codes recorded; regenerated after the cleanup pass).

## Scope (from directive, T3 block)
Graph + `sample_project` fixtures. LangGraph breakdown with a recorded/fake LLM. Deterministic
build. Propose → accept/reject through the commit pipeline (actor `user`). Canonical export
comparison. Layer 1 gating tests. Layer 2 live-LLM script (reported, not gating).

## Acceptance criteria

| Criterion | Result | Evidence |
|---|---|---|
| Sample script yields graph with 0 validator errors | PASS | `test_sample_script_builds_clean_graph` (file + postgres): `check_graph == []`; `validate_graph.py` on the exported nodes exits 0; 29 nodes created |
| 0 orphan refs | PASS | same test: `orphan_ref_count == 0` (parent, children and link targets) |
| Inferred fields tagged | PASS | `test_inferred_and_ambiguous_tagging`: every provenance path exists in data; explicit ⇔ grounded (quote found in source); every visual field is explicit-grounded or inferred/ambiguous; `SC01_SH01.data.lens` = inferred |
| UPDATE 1: one changed shot, rev +1, updated_at from fixed clock | PASS | `test_update_dialogue_changes_exactly_one_shot`: changed nodes = `[SC01_SH02]`; rev 0→1; `meta.updated_at` = T1 |
| UPDATE 2: all nodes outside the impact set identical (incl. state) | PASS | same test: every other canonical node byte-identical to before |
| UPDATE 3: impact set = analyzer output; flag-only; rev/updated_at unchanged | PASS | dialogue change: analyzer set = `[]` = stale set. Character change (`test_update_character_stale_set_is_exact`): analyzer set = stale set = `{SC01_SH01, SC01_SH02, SC02_SH01, SC02_SH03}`; differing fields exactly `{state.stale, state.stale_reason}`; rev and updated_at unchanged |
| UPDATE 4: locked nodes identical; contradiction → conflict item, no write | PASS | `test_locked_target_gets_conflict_not_write` (CHR_01 approved: snapshot unchanged, conflict `locked_target`); `test_locked_dependent_gets_conflict_not_stale` (SC01_SH02 approved: untouched, conflict `locked_dependent`, other three shots stale) |
| UPDATE 5: existing ids unchanged | PASS | both update tests: id set before == after; keymap is reused on re-run |
| Determinism: two runs byte-identical canonical nodes incl. updated_at | PASS | `test_determinism_two_runs_byte_identical`: fixed clock, recorded LLM, keymap ids; every node file equal; `updated_at` = T0 |
| Manifest determinism (rebuild from same nodes is byte-identical) | PASS | same test: manifest bytes equal across runs (same project_id) and across repeated rebuilds |
| content vs flags: flag-only changes do not bump rev or updated_at | PASS | stale writes use `save_many(..., stamp=False)`; asserted in the update-character test and the locked-dependent test |
| Fixture note: shot dialogue change → empty impact set | PASS | `test_update_dialogue_changes_exactly_one_shot` |
| Fixture note: character change → exact set of linking shots become stale | PASS | `test_update_character_stale_set_is_exact` |
| Postgres primary; canonical comparison on repository export | PASS | all 15 scenarios run on `file` and `postgres` backends via `export_canonical(repo)` |
| Sample is removable (loaded via app pipeline, then purged) | PASS | `test_sample_loads_through_app_and_is_removable` (file + postgres): 29 nodes loaded; after `purge()` nodes, pending meta and manifest are all gone |
| AppContext default backend is Postgres | PASS | `test_appcontext_defaults_to_postgres` (runs once per backend loop; the backend parameter is not used by this test, so the two runs are identical) |
| Layer 1 gating (CI, deterministic) | PASS 30/30 (15 × 2 backends) | `docs/T3_TEST_RUN.txt` |
| Layer 2 live-LLM eval | NOT RUN | `ANTHROPIC_API_KEY` is not set in this environment. Script exists (`backend/scripts/live_breakdown_eval.py`) and fails cleanly with exit 1 (verified). Not gating |

### Test output (T3 suite, copied from `docs/T3_TEST_RUN.txt`)

```
===== tests/test_t3_breakdown.py =====

== backend: file ==
  ✅ test_sample_script_builds_clean_graph
  ✅ test_inferred_and_ambiguous_tagging
  ✅ test_determinism_two_runs_byte_identical
  ✅ test_no_op_second_run
  ✅ test_update_dialogue_changes_exactly_one_shot
  ✅ test_update_character_stale_set_is_exact
  ✅ test_locked_target_gets_conflict_not_write
  ✅ test_locked_dependent_gets_conflict_not_stale
  ✅ test_stale_rev_mismatch_is_409_and_writes_nothing
  ✅ test_reject_writes_nothing
  ✅ test_per_type_data_validation_is_enforced
  ✅ test_breakdown_is_a_langgraph_and_agents_do_not_write
⚠️  No ANTHROPIC_API_KEY found. Using MockProvider.
  ✅ test_appcontext_defaults_to_postgres
⚠️  No ANTHROPIC_API_KEY found. Using MockProvider.
  ✅ test_sample_loads_through_app_and_is_removable
  ✅ test_production_requires_database_url
Scenarios [file]: 15 passed, 0 failed, 15 total

== backend: postgres ==
  ✅ test_sample_script_builds_clean_graph
  ✅ test_inferred_and_ambiguous_tagging
  ✅ test_determinism_two_runs_byte_identical
  ✅ test_no_op_second_run
  ✅ test_update_dialogue_changes_exactly_one_shot
  ✅ test_update_character_stale_set_is_exact
  ✅ test_locked_target_gets_conflict_not_write
  ✅ test_locked_dependent_gets_conflict_not_stale
  ✅ test_stale_rev_mismatch_is_409_and_writes_nothing
  ✅ test_reject_writes_nothing
  ✅ test_per_type_data_validation_is_enforced
  ✅ test_breakdown_is_a_langgraph_and_agents_do_not_write
⚠️  No ANTHROPIC_API_KEY found. Using MockProvider.
  ✅ test_appcontext_defaults_to_postgres
⚠️  No ANTHROPIC_API_KEY found. Using MockProvider.
  ✅ test_sample_loads_through_app_and_is_removable
  ✅ test_production_requires_database_url
Scenarios [postgres]: 15 passed, 0 failed, 15 total

Results: 30 passed, 0 failed, 30 total
exit=0
```

### Full regression (same run)

| Suite | Result |
|---|---|
| test_core | 10/10 |
| test_p2_chat | 6/6 |
| test_p3_llm | 8/8 |
| test_p4_api | 7/7 |
| test_t2_engine | 14/14 |
| test_t3_breakdown (file + postgres) | 30/30 |
| frontend `npm run build` (tsc + vite) | exit 0 |
| API smoke: `GET /`, `/api/manifest` (via :8000 and Vite proxy :5173) | 200 |
| validate_contracts.py | passed (20 types covered, all nodes pass) |

### Mutation checks (the tests must catch real faults)

Run on a scratch copy, not the working tree, before the cleanup pass. The cleanup did not change the T3 logic, but these were not re-run:
- **A.** Stale writes stamped (`updated_at` bumped on flag-only writes): 4 assertions fail (`test_update_character_stale_set_is_exact`, `test_locked_dependent_gets_conflict_not_stale`, both backends).
- **B.** Lock check bypassed in `commit_batch`: `test_locked_target_gets_conflict_not_write` fails (both backends).

## Design as implemented

- **Graph** (`backend/core/graphs/breakdown.py`, LangGraph `StateGraph`): `extract → build → check`. The extract node calls the extractor (recorded or live). Build is deterministic. Check runs the envelope, data schema, registry, provenance, state-machine, graph-reference and parent/child symmetry checks.
- **Extractors** (`backend/core/graphs/extractors.py`): `RecordedExtractor` keys each recording by `sha256(prompt_version + scenario + brief)`. A missing recording raises `RecordingMissing`; there is no silent fallback. `AnthropicExtractor` is the live path and can write a recording.
- **Ids**: a keymap (`_index/meta/breakdown_keymap.json`) maps `kind:key` to the id. Re-runs reuse ids; new entities take the lowest free number.
- **Provenance**: `explicit` requires a verbatim quote (single line) found in the source. The quote's line is recorded in `meta.source_refs`. Fields with no evidence are `inferred`. Fields the model flags are `ambiguous`.
- **Propose / accept / reject**: `propose_breakdown` writes only a pending meta record (`breakdown_pending`) with creates and per-node patches carrying `base_rev`. `accept_breakdown` calls `commit_batch(actor="user")`, which is all-or-nothing and checks `rev == base_rev` (409, nothing written). `reject_breakdown` writes no node.
- **Impact**: `ImpactAnalyzer` follows `links` only. Containment does not propagate. Locked nodes are never marked stale; they become `locked_dependent` conflicts.
- **Commit order (T3)**: RBAC → apply patch in memory → `_check_refs` → rev check → single `save_many` → rebuild manifest → events.

## Files changed / added

Modified (tracked):
- `backend/assets/schemas/beat.schema.json`, `category.schema.json`, `character.schema.json`, `prompt.schema.json` — added fields that `type_registry.json` write_scope already lists (see Deviations D3).
- `backend/core/api/dependencies.py` — schema map key fixed to `<type>` (was `<type>.schema`). `AppContext(project_dir, assets_dir, backend, dsn)`: Postgres by default, `HADDI_REPO_BACKEND=file` overrides; `backend` argument overrides both.
- `backend/core/engine/commit_pipeline.py` — `commit_batch`, `record_pending`, `_persist` (single `save_many`, stale writes unstamped, `locked_dependent` conflicts), `_check_refs`.
- `backend/core/engine/impact.py` — links-only BFS, `locked_conflicts`, `mark_stale`, `get_impact_preview`.
- `backend/core/engine/patch_engine.py` — `validate_node`; write scope skipped for `user`; schema error path rendered as a plain string.
- `backend/core/engine/rbac.py` — `can_write` returns True for `user`; locks still enforced.
- `backend/core/store/file_repository.py` — injectable clock, `save(stamp)`, atomic `save_many`, meta documents, `purge()`.
- `backend/core/store/postgres_repository.py` — injectable clock, `save_many` in one transaction, `haddi_meta` table, `purge()` (deletes this project's rows in all three tables).
- `backend/tests/test_core.py`, `test_p2_chat.py`, `test_p3_llm.py`, `test_p4_api.py`, `test_t2_engine.py` — schema-key fix; placeholder role values replaced with enum values (D2); T2 palette fixture uses the object shape (D2). `test_t2_engine.py` and `test_p4_api.py` now pass `backend="file"` explicitly to `AppContext`, because they seed files on disk (D14).

Added (untracked):
- `backend/core/store/canonical.py` — `canonical_bytes`, `export_canonical`.
- `backend/core/graphs/__init__.py`, `backend/core/graphs/extractors.py`, `backend/core/graphs/breakdown.py`.
- `backend/assets/prompts/breakdown_extract.md` — extraction prompt, `breakdown-extract@1`.
- `backend/scripts/live_breakdown_eval.py` — Layer 2 (not gating).
- `backend/tests/test_t3_breakdown.py` — Layer 1 gating tests (24 = 12 × 2 backends).
- `sample_project/scenario.md`, `sample_project/creative_brief.md` — **authored by the agent; see D1.**
- `sample_project/fixtures/scenario_update_dialogue.md`, `sample_project/fixtures/scenario_update_character.md` — one-line edits of the scenario.
- `sample_project/fixtures/llm_recordings/{base,update_dialogue,update_character}.json` — **hand-authored recorded responses; see D1.**
- `docs/T3_REPORT.md`, `docs/T3_TEST_RUN.txt`.

## Deviations (every one, including those that were needed to make the tests real)

- **D1. Sample script, brief and recorded LLM responses were authored by the agent.** `sample_project/` had no script. The user chose to keep a sample, loaded through the app and removable, not a hard-wired default. Production code has no reference to `sample_project/`; only tests and `scripts/live_breakdown_eval.py` read it. The recordings are hand-written extraction outputs, not real model output. **Consequence:** Layer 1 proves the pipeline (grounding, build, checks, propose/accept, update semantics, determinism). It does **not** prove that a real LLM extracts these fields correctly. That is Layer 2, which has not been run.
- **D2. Per-type validation was previously silently skipped (T2 defect), now enforced.** `PatchEngine.type_schemas` was keyed by file stem; lookups by type returned None. Fixed. Enforcing it made existing T2 test fixtures fail, because they used placeholder values not in the schema enums (`role` = `a`, `b`, `antihero`, `villain`, `hero`, `x`, `y`, `z`, `ok`, `nope`, `pending-ok`), and T2's `global_palette` used strings where the schema requires objects `{hex, name, role}`. I replaced these with valid enum values (27 role values across 5 test files, plus one palette fixture). The assertions and the tested behaviour are unchanged.
- **D3. Four T1 contract gaps fixed.** `type_registry.json` `write_scope` listed fields that the per-type schemas did not declare, and the schemas have `additionalProperties: false`. Added as optional string/object properties: `category.description`, `character.backstory`, `beat.description`, `prompt.{prompt_text, negative_prompt, model, parameters}`. T1 validation did not catch this because no sample used these fields.
- **D4. Dialogue shape.** The schema requires `{character_id, text}`. The prompt contract emits `{speaker: <character key>, line}`. The build resolves `speaker` to the character id and `line` to `text`. An unknown speaker is a hard error.
- **D5. `order`, `kind`, `uri` are structural and tagged `explicit` without a quote.** They are set by the builder, not extracted. My reading of "inferred fields" excludes them. **Needs confirmation.**
- **D6. The "visual fields" list in the inferred-field test is my definition** (shot_size, angle, lens, movement, first_frame_composition, music_cue, anatomy_proportions, face_dna, hair_dna, default_atmosphere, spatial_layout, architecture_era, scale_reference, hero_elements, dimensions, season, signature_marks). The directive does not enumerate them. **Needs confirmation.**
- **D7. Locked dependents become conflicts, not stale flags. Confirmed by the user.** Locked node is untouched, a `locked_dependent` conflict is recorded, and the other dependents are marked stale.
- **D8. Layout (open question e).** Code is under `backend/core/` (graphs in `backend/core/graphs/`). This is tentative until the user answers.
- **D9. `AppContext` now defaults to Postgres.** Decided by the user (open question d). The file backend stays available. Only the two suites that seed files on disk pin `backend="file"`.
- **D10. `base_rev` was already present.** The pending changes carry `base_rev` and `commit_batch` enforces it. It is tested by `test_stale_rev_mismatch_is_409_and_writes_nothing`. No separate change was needed.
- **D11. Not done: `expected_rev` on the direct API** stays optional (open question c). Not yet asked of the user.
- **D12. Layer 2 not executed.** No API key in this environment.
- **D13. Stale duplicate package `backend/app/`. Resolved in the cleanup pass.** It had no importer, script or test reference. It was removed, together with the unused duplicate `backend/prompts/` and top-level `schemas/`. Git history keeps them.
- **D14. Existing suites pinned to the file backend.** `test_t2_engine.py` and `test_p4_api.py` seed files with `FileRepository` and then build `AppContext` on the same folder. Without `backend="file"` they would read Postgres and not see the seeded data. Their assertions are unchanged.

## Commit / push status

- Committed: `135b1c5` (feat T3) and `89827fb` (docs status). Pushed to `origin/main` in `0d1390c` (rename) and later in `bcf237f` (directive ID, production DSN rule). The token is read from the token file in a one-off command and is never written to files or logs.

## Cleanup pass (after the rename, before T4)

Requested by the user: remove everything the rename made unused and prepare the repo for production. Each removal was checked for importers, scripts and tests first.

- Removed: `backend/app/` (D13), `backend/prompts/` (exact duplicate of `backend/assets/prompts/`), top-level `schemas/` (exact duplicate of `backend/assets/type_registry.json`, plus an empty `{types}` folder), `backend/scripts/explode.py` and `assemble.py` (legacy converters, no references), `docs/RENAME_NOTES.md`, `docs/RENAME_TEST_RUN.txt`, the empty `ops/` folder, and the tracked runtime output `sample_project/test_samples/{_runs,_index,_views}` (regenerated by the app; now in `.gitignore`).
- Moved in: the SPA from `/home/user/frontend` to `frontend/`. It was outside the repo, so GitHub did not have it. The copy was verified (`diff`) and the outside copy was removed. Template leftovers were removed (`App.css`, `src/assets/`, `public/icons.svg`).
- Fixed so the production build passes: `npm run build` (`tsc -b && vite build`) failed with 6 type errors in the SPA. The previous check ran only `vite build`. The fix was type-only, plus one dead loop and one unused request removed. **Known gap (T6):** the UI still loads a fixed list of sample node ids because there is no node-list endpoint yet.
- API changes: CORS is now explicit (`HADDI_CORS_ORIGINS`, default none; was `*` with credentials). The root endpoint no longer exposes the project path or the dev-phase table. New entry point `backend/server.py` (`HADDI_PROJECT_DIR`). `backend/requirements.txt` pinned to the tested versions; the unused `python-multipart` was removed. New `.env.example`. README rewritten.
- Names: Persian display name **هادی** added to the SPA header, page title, OpenAPI title and root endpoint. `haddi` remains the code and identifier name. The audit file moved into `docs/haddi_AUDIT_T0.md`.
- Left as is, on purpose: `schemas/envelope.schema.json` `$id` contains `graph-core`. It is a schema identifier, and changing it would change the contract. Historical text in `docs/T1_REPORT.md` and `docs/haddi_AUDIT_T0.md` keeps the old names as history.
- Sample project removability: `test_sample_loads_through_app_and_is_removable` covers it on both backends (see the acceptance table).

## Next-task proposal (not started)

After T3 is confirmed, T4 `scoped_chat_graph`. Still open before T4: D5/D6 (inferred-field definitions, `order/kind/uri` as explicit, the visual field list), D8 (layout), D11 (`expected_rev`). Layer 2 can run once `ANTHROPIC_API_KEY` is available, and its results will be reported without gating.
