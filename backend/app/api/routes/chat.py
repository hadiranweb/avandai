"""
Chat API Routes.

Endpoints:
- POST /api/chat/{node_id} — Start or continue chat session
- GET /api/sessions — List all sessions
- GET /api/sessions/{session_id} — Get session details
- POST /api/sessions/{session_id}/commit — Commit pending patches
- POST /api/sessions/{session_id}/discard — Discard pending patches
- DELETE /api/sessions/{session_id} — Delete session
"""

from fastapi import APIRouter, HTTPException, Depends
from typing import Optional

from ..schemas import (
    ChatRequest, ChatResponse, CommitRequest, CommitResponse,
    SessionListResponse, SessionInfo, ErrorResponse
)
from ..dependencies import get_context, AppContext

router = APIRouter(prefix="/api", tags=["chat"])


@router.post("/chat/{node_id}", response_model=ChatResponse, responses={404: {"model": ErrorResponse}})
async def chat(node_id: str, request: ChatRequest, ctx: AppContext = Depends(get_context)):
    """
    Start or continue a scoped chat session focused on a node.
    
    The LLM will analyze the node, optionally use tools, and respond.
    If session_id is provided, continues an existing session.
    """
    result = ctx.chat_engine.chat(
        node_id=node_id,
        user_message=request.message,
        agent_type=request.agent_type,
        session_id=request.session_id
    )
    
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    
    return ChatResponse(**result)


@router.get("/sessions", response_model=SessionListResponse)
async def list_sessions(ctx: AppContext = Depends(get_context)):
    """List all active chat sessions."""
    sessions = ctx.chat_engine.list_sessions()
    return SessionListResponse(sessions=sessions)


@router.get("/sessions/{session_id}", response_model=SessionInfo, responses={404: {"model": ErrorResponse}})
async def get_session(session_id: str, ctx: AppContext = Depends(get_context)):
    """Get details of a specific session."""
    session = ctx.session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    
    return SessionInfo(
        session_id=session.session_id,
        focused_node_id=session.focused_node_id,
        agent_type=session.agent_type,
        message_count=len(session.messages),
        pending_count=len(session.pending_patches),
        last_active=session.last_active
    )


@router.post("/sessions/{session_id}/commit", response_model=CommitResponse)
async def commit_session(session_id: str, ctx: AppContext = Depends(get_context)):
    """
    Commit all pending patches in a session.
    
    Applies patches to nodes, validates, saves, and marks downstream stale.
    """
    results = ctx.chat_engine.commit_all(session_id)
    return CommitResponse(results=results)


@router.post("/sessions/{session_id}/discard")
async def discard_session(session_id: str, ctx: AppContext = Depends(get_context)):
    """Discard all pending patches in a session."""
    count = ctx.chat_engine.discard_all(session_id)
    return {"discarded": count}


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str, ctx: AppContext = Depends(get_context)):
    """Delete a session and its history."""
    deleted = ctx.session_manager.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return {"deleted": True, "session_id": session_id}
