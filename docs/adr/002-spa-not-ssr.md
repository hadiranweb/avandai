# ADR-002: SPA (React + Vite), Not SSR (Next.js/Remix)

## Status
Accepted

## Context
The frontend needs to render a graph visualization, node inspector, scoped chat interface, and pipeline controls. Framework options include Next.js (SSR), Remix (SSR), or plain React SPA with Vite.

## Decision
**React + TypeScript + Vite (SPA).** No server-side rendering.

- Frontend is a static SPA served by nginx
- All data fetching happens client-side via REST API
- No Next.js, no Remix, no SSR frameworks

## Rationale
1. **Separation of concerns**: Backend (Python/FastAPI) owns all business logic; frontend owns only UI
2. **Simplified deployment**: Static files + nginx = fast, cacheable, CDN-friendly
3. **No hybrid complexity**: Avoid confusion about where logic lives (server vs client)
4. **Developer experience**: Vite's HMR is faster than Next.js dev server
5. **Consistent with directive**: "TypeScript role: UI only"

## Consequences
- ✅ Clear boundary: Python = logic, TypeScript = UI
- ✅ Fast initial load (static assets)
- ✅ Easy CDN deployment
- ❌ First paint requires JS execution
- ❌ No SEO benefits (not needed for internal tool)
- ❌ Requires separate API server

## Implementation
- `frontend/` — React + Vite + TypeScript
- `frontend/src/api/` — Generated client from OpenAPI
- `frontend/src/features/` — Graph, inspector, chat, review, ingest UI
- `frontend/src/state/` — Zustand stores
- Reverse proxy (Caddy/nginx) routes `/api/*` to Python backend, `/` to frontend
