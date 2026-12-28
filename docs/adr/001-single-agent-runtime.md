# ADR-001: Single Agent Runtime (Python + LangGraph)

## Status
Accepted

## Context
The project requires an AI agent system for scoped chat with production entities (characters, scenes, shots, etc.). Multiple runtime options exist: Python (LangGraph, LangChain), TypeScript (custom loops), or hybrid approaches.

## Decision
**Python + LangGraph is the ONLY agent runtime.** No other agent loop may exist anywhere in the codebase.

- All LLM calls, tool execution, persona routing, and state management happen in Python
- TypeScript is restricted to UI rendering, forms, and API client only
- No LLM calls, RBAC, patch logic, intent detection, or agent loops in TypeScript

## Rationale
1. **LangGraph maturity**: Python's LangGraph provides battle-tested state machines, checkpointing, and tool integration
2. **Single source of truth**: One agent runtime eliminates duplication and divergence
3. **Type safety**: Python's type system + Pydantic provides strong validation at runtime boundaries
4. **Ecosystem**: Rich Python ecosystem for LLM integration (Anthropic, OpenAI, LangChain)

## Consequences
- ✅ Consistent agent behavior across all node types
- ✅ Centralized validation (RBAC, schema, graph) in one place
- ✅ Easier testing and debugging
- ❌ Requires Python runtime for all agent operations
- ❌ TypeScript cannot perform autonomous agent tasks

## Implementation
- `backend/core/chat/` — Chat engine, context builder, tools
- `backend/core/llm/` — LLM providers (Anthropic, Mock)
- `backend/app/graphs/` — LangGraph state machines (scoped_chat_graph, breakdown_graph)
- `frontend/` — UI only, no agent logic
