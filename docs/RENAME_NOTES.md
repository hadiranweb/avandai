# Rename: AVANDAI / vcos → haddi

Decision by the user: the platform is named **haddi**. Persian spelling (هادّی or هاددی) not yet chosen; code and docs use the Latin name.

## What changed
| Area | Before | After |
|---|---|---|
| Repo folder | `/home/user/avandai` | `/home/user/haddi` |
| Env vars | `AVANDAI_DATABASE_URL`, `AVANDAI_REPO_BACKEND`, `AVANDAI_BREAKDOWN_MODEL` | `HADDI_DATABASE_URL`, `HADDI_REPO_BACKEND`, `HADDI_BREAKDOWN_MODEL` |
| Postgres tables (new repo) | `avandai_nodes`, `avandai_manifest`, `avandai_meta` | `haddi_nodes`, `haddi_manifest`, `haddi_meta` |
| Postgres tables (old vcos prototype, data kept) | `vcos_*` (10 tables; 103 nodes, 165 events, 27 runs, …) | `haddi_legacy_*` (renamed in place, row counts verified) |
| Index names | `idx_avandai_*`, `avandai_*_pkey`, `vcos_*` | `idx_haddi_*`, `haddi_*`, `haddi_legacy_*` |
| Directive ID | `PARDEKHAN-MVP-001` | `haddi-MVP-001` (code, reports, audit file `haddi_AUDIT_T0.md`) |
| Frontend title / package name | `frontend` | `haddi` |
| Old prototype folder | `/home/user/vcos-proposal` | `/home/user/haddi-proposal` (`/api/vcos` → `/api/haddi`, `src/lib/vcos` → `src/lib/haddi`, drizzle tables → `haddi_legacy_*`, `VCOS_*` env → `HADDI_*`) |

## Not changed (on purpose)
- GitHub remote `hadiranweb/avandai`: the repository name on GitHub is unchanged.
- Git history: commit messages keep the names they were written with.
- Database name `app_db` (shared; not a product name).
- `backend/app/` (stale package, see T3 report D13).

## Environments
- **Production** (GitHub-hosted pipeline): `HADDI_ENV=production` and `HADDI_DATABASE_URL` are required. Without the DSN the repository refuses to start (no dev fallback).
- **Internal sandbox**: dev scale. Local Postgres at `localhost:5432` (dev default DSN), a sample project in Postgres (`haddi-sample`, loaded through the app with recorded LLM responses), live previews for review (API `:8000`, Vite `:5173`).
- Items that cannot run at production size here (live LLM, Docker, CI) are dev-scale in the sandbox. Their production form is the config above.
