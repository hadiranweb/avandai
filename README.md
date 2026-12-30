# هادی (haddi) — Visual Content OS

Fractal micro-document graph engine for AI-assisted animation production. Every entity (project, category, character, shot, beat, …) is an isolated JSON envelope with its own revision, and all changes pass one commit pipeline.

## Layout

```
backend/
  core/            engine (commit pipeline, RBAC, locks, impact, manifest), store (Postgres, file),
                   chat (scoped agents), graphs (LangGraph breakdown), llm (provider), api (FastAPI)
  assets/          JSON Schemas, type_registry.json, agent prompts (single source of truth)
  scripts/         validate_graph.py, render_views.py, export_canvas.py, live_breakdown_eval.py
  tests/           Layer 1 deterministic suites (fake/recorded LLM, no network)
frontend/          React + TypeScript + Vite SPA. UI only: no LLM, RBAC, patch or agent logic.
sample_project/    Sample script, brief, recorded LLM responses. Loaded through the app; removable.
docs/              Phase reports (T1–T3), test-run logs, architecture decision records (docs/adr)
validate_contracts.py   Contract check: registry, schemas, sample nodes
```

## Principles

1. **Single agent runtime**: Python + LangGraph. No LLM logic in TypeScript.
2. **Agents never write storage**: they emit pending patches; the user accepts or rejects them.
3. **One commit pipeline**: RBAC → apply in memory → JSON Schema → graph validation → rev check (`If-Match`) → atomic write → manifest rebuild → impact/stale propagation → event.
4. **Optimistic locking**: stale `base_rev` or `expected_rev` gives 409 and writes nothing. Locked or approved nodes accept no agent write.
5. **Derived manifest**: `_index/graph.manifest.json` is regenerated, never authored. Byte-identical for the same nodes.
6. **Stale, never silent**: upstream changes flag downstream nodes (`state.stale`); locked dependents get a conflict item instead.

## Configuration

Copy `.env.example` to `.env`, or export the variables in the process environment. The backend does not load `.env` automatically.

| Variable | Default | Meaning |
|---|---|---|
| `HADDI_ENV` | `development` | `production` requires `HADDI_DATABASE_URL`; the development DSN is refused. |
| `HADDI_DATABASE_URL` | dev DSN on `localhost:5432/app_db` | PostgreSQL DSN. |
| `HADDI_REPO_BACKEND` | `postgres` | `file` keeps JSON files on disk (development only). |
| `HADDI_CORS_ORIGINS` | empty | Comma-separated origins. Empty means same-origin only. |
| `ANTHROPIC_API_KEY` | unset | Enables the live Claude path. Without it the mock provider is used. |
| `HADDI_BREAKDOWN_MODEL` | provider default | Model for breakdown extraction. |

## Run

Backend (Python 3.13 tested, PostgreSQL 17 for the default backend):

```bash
cd backend
pip install -r requirements.txt
HADDI_PROJECT_DIR=/path/to/project uvicorn server:app --host 0.0.0.0 --port 8000
```

Frontend:

```bash
cd frontend
npm ci
npm run dev     # http://localhost:5173, proxies /api to :8000
npm run build   # type-check + production bundle in dist/
```

## Tests

```bash
cd backend
python3 tests/test_core.py && python3 tests/test_p2_chat.py && python3 tests/test_p3_llm.py \
  && python3 tests/test_p4_api.py && python3 tests/test_t2_engine.py && python3 tests/test_t3_breakdown.py
cd .. && python3 validate_contracts.py
```

Full output of the last run: `docs/T3_TEST_RUN.txt`. The live-LLM evaluation (`backend/scripts/live_breakdown_eval.py`) needs `ANTHROPIC_API_KEY`, is not part of the gate, and is reported separately.

## Status

- T0 audit, T1 contracts, T2 core engine, T3 breakdown graph: implemented. T3 awaits user confirmation.
- Next: T4 scoped chat graph, T5 API + SSE, T6 UI wiring, T7 Docker + CI, T8 exports + E2E.
- Not production-ready yet: no container image, no CI pipeline (T7), no auth layer, and the UI still loads a fixed sample id list (T6).

## License

Private — all rights reserved.
