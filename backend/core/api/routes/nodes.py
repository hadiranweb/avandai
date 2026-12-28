"""
Node API Routes.

Endpoints:
- GET /api/nodes/{node_id} — Read a node
- GET /api/nodes/{node_id}/children — List children
- GET /api/nodes/{node_id}/context — Get scoped context
- POST /api/nodes/{node_id}/patch — Apply a patch (admin)
- POST /api/nodes/{node_id}/status — Change node status
"""

from fastapi import APIRouter, HTTPException, Depends
from typing import Optional

from ..schemas import (
    NodeResponse, NodeListResponse, ContextResponse,
    PatchRequest, StatusRequest, ErrorResponse
)
from ..dependencies import get_context, AppContext

router = APIRouter(prefix="/api", tags=["nodes"])


@router.get("/nodes/{node_id}", response_model=NodeResponse, responses={404: {"model": ErrorResponse}})
async def read_node(node_id: str, ctx: AppContext = Depends(get_context)):
    """Read a node by ID."""
    node = ctx.repo.load(node_id)
    if not node:
        raise HTTPException(status_code=404, detail=f"Node '{node_id}' not found")
    
    return NodeResponse(
        id=node["id"],
        type=node["type"],
        title=node["title"],
        summary=node["summary"],
        rev=node["rev"],
        status=node["state"]["status"],
        locked=node["state"]["locked"],
        stale=node["state"]["stale"],
        data=node["data"],
        provenance=node.get("provenance", {}),
        parent=node.get("parent"),
        children=node.get("children", []),
        links=node.get("links", []),
        meta=node.get("meta", {})
    )


@router.get("/nodes/{node_id}/children", response_model=NodeListResponse, responses={404: {"model": ErrorResponse}})
async def list_children(node_id: str, ctx: AppContext = Depends(get_context)):
    """List children of a node."""
    node = ctx.repo.load(node_id)
    if not node:
        raise HTTPException(status_code=404, detail=f"Node '{node_id}' not found")
    
    children = []
    for child_id in node.get("children", []):
        child = ctx.repo.load(child_id)
        if child:
            children.append({
                "id": child["id"],
                "type": child["type"],
                "title": child["title"],
                "status": child["state"]["status"],
                "locked": child["state"]["locked"]
            })
    
    return NodeListResponse(nodes=children)


@router.get("/nodes/{node_id}/context", response_model=ContextResponse, responses={404: {"model": ErrorResponse}})
async def get_context_for_node(node_id: str, ctx: AppContext = Depends(get_context)):
    """Get scoped context for a node (target + neighbors + rules)."""
    context = ctx.context_builder.build_context(node_id)
    if "error" in context:
        raise HTTPException(status_code=404, detail=context["error"])
    
    return ContextResponse(
        target=context.get("target", {}),
        parent=context.get("parent"),
        children=context.get("children", []),
        outgoing=context.get("outgoing", []),
        incoming=context.get("incoming", []),
        global_rules=context.get("global_rules", [])
    )


@router.post("/nodes/{node_id}/patch", responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}})
async def apply_patch(node_id: str, request: PatchRequest, ctx: AppContext = Depends(get_context)):
    """
    Apply a patch to a node (admin endpoint).
    
    Validates write scope, schema, and locking before applying.
    """
    node = ctx.repo.load(node_id)
    if not node:
        raise HTTPException(status_code=404, detail=f"Node '{node_id}' not found")
    
    try:
        new_node = ctx.patch_engine.apply_and_validate(node, request.patch, request.agent_type)
        ctx.repo.save(new_node)
        
        ctx.events.emit("node.patched", {
            "id": node_id,
            "patch": request.patch,
            "by": request.agent_type,
            "reasoning": request.reasoning
        }, node_id=node_id)
        
        return {
            "status": "applied",
            "node_id": node_id,
            "new_rev": new_node["rev"]
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/nodes/{node_id}/status", responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}})
async def change_status(node_id: str, request: StatusRequest, ctx: AppContext = Depends(get_context)):
    """Change the status of a node."""
    node = ctx.repo.load(node_id)
    if not node:
        raise HTTPException(status_code=404, detail=f"Node '{node_id}' not found")
    
    # Import ScopedChatTools for mark_node
    from ...chat.tools import ScopedChatTools
    
    tools = ScopedChatTools(
        repo=ctx.repo,
        patch_engine=ctx.patch_engine,
        rbac=ctx.rbac,
        locking=ctx.locking,
        impact_analyzer=ctx.chat_engine.impact,
        event_bus=ctx.events,
        manifest_builder=ctx.chat_engine.manifest_builder,
        type_registry=ctx.type_registry,
        agent_type=request.agent_type,
        focused_node_id=node_id
    )
    
    result = tools.mark_node(node_id, request.status)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    
    return result
