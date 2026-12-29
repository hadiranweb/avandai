"""
Pydantic schemas for API request/response models.
"""

from pydantic import BaseModel, Field
from typing import Optional
from datetime import datetime


# ===== Chat =====

class ChatRequest(BaseModel):
    """Request to start or continue a chat session."""
    message: str = Field(..., description="User message")
    agent_type: Optional[str] = Field(None, description="Override agent type")
    session_id: Optional[str] = Field(None, description="Continue existing session")


class ToolCallResult(BaseModel):
    """Result of a tool call."""
    tool: str
    arguments: dict
    result: dict


class PendingPatchResponse(BaseModel):
    """A pending patch in the response."""
    node_id: str
    patch: list
    reasoning: str
    agent_type: str
    timestamp: str


class ChatResponse(BaseModel):
    """Response from a chat request."""
    response: str
    session_id: str
    agent_type: str
    focused_node: str
    iterations: int
    tool_calls: list
    pending_patches: list
    usage: Optional[dict] = None


class CommitRequest(BaseModel):
    """Request to commit pending patches."""
    session_id: str


class CommitResponse(BaseModel):
    """Response from commit request."""
    results: list


# ===== Nodes =====

class NodeResponse(BaseModel):
    """Response with node data."""
    id: str
    type: str
    title: str
    summary: str
    rev: int
    status: str
    locked: bool
    stale: bool
    data: dict
    provenance: dict
    parent: Optional[str] = None
    children: list
    links: list
    meta: dict


class NodeListResponse(BaseModel):
    """Response with list of node summaries."""
    nodes: list


class PatchRequest(BaseModel):
    """Request to apply a patch."""
    patch: list = Field(..., description="RFC 6902 patch operations")
    agent_type: str = Field(..., description="Agent type for write scope")
    reasoning: str = Field("", description="Why this change")
    expected_rev: Optional[int] = Field(
        None, description="If-Match rev for optimistic locking (409 on mismatch)"
    )


class StatusRequest(BaseModel):
    """Request to change node status."""
    status: str = Field(..., description="New status (draft/in_review/approved)")
    agent_type: str = Field(..., description="Agent making the change")


class ContextResponse(BaseModel):
    """Response with scoped context."""
    target: dict
    parent: Optional[dict] = None
    children: list
    outgoing: list
    incoming: list
    global_rules: list


# ===== Manifest =====

class ManifestResponse(BaseModel):
    """Response with graph manifest."""
    total_nodes: int
    total_edges: int
    generated_at: str


class ValidationResponse(BaseModel):
    """Response from graph validation."""
    valid: bool
    errors: list
    warnings: list
    node_count: int


# ===== Types =====

class TypeInfo(BaseModel):
    """Info about a node type."""
    name: str
    schema_version: str
    agents: list
    write_scope: list
    allowed_parent: list
    allowed_children: list
    allowed_links: dict


class TypeRegistryResponse(BaseModel):
    """Response with type registry."""
    types: list


# ===== Sessions =====

class SessionInfo(BaseModel):
    """Info about a chat session."""
    session_id: str
    focused_node_id: str
    agent_type: str
    message_count: int
    pending_count: int
    last_active: str


class SessionListResponse(BaseModel):
    """Response with list of sessions."""
    sessions: list


# ===== Events =====

class EventInfo(BaseModel):
    """Info about an event."""
    id: int
    type: str
    timestamp: str
    data: dict
    node_id: Optional[str] = None


# ===== Error =====

class ErrorResponse(BaseModel):
    """Error response."""
    error: str
    detail: Optional[str] = None
