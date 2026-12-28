"""
Events API Routes — SSE Streaming.

Endpoints:
- GET /api/events — Get recent events
- GET /api/events/stream — SSE stream (real-time)
"""

import asyncio
import json
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from typing import Optional

from ..schemas import EventInfo
from ..dependencies import get_context, AppContext

router = APIRouter(prefix="/api", tags=["events"])


@router.get("/events", response_model=list)
async def get_events(
    event_type: Optional[str] = None,
    node_id: Optional[str] = None,
    since_id: Optional[int] = None,
    ctx: AppContext = Depends(get_context)
):
    """
    Get recent events.
    
    Optional filters:
    - event_type: Filter by event type (e.g., "node.patched")
    - node_id: Filter by node ID
    - since_id: Only events after this ID
    """
    kwargs = {}
    if event_type:
        kwargs["event_type"] = event_type
    if node_id:
        kwargs["node_id"] = node_id
    if since_id is not None:
        kwargs["since_id"] = since_id
    
    events = ctx.events.get_events(**kwargs)
    
    return [
        {
            "id": e["id"],
            "type": e["type"],
            "timestamp": e["timestamp"],
            "data": e.get("data", {}),
            "node_id": e.get("node_id")
        }
        for e in events
    ]


@router.get("/events/stream")
async def event_stream(request: Request, ctx: AppContext = Depends(get_context)):
    """
    SSE stream of real-time events.
    
    Client connects and receives events as they happen.
    Events are formatted as Server-Sent Events.
    """
    async def generate():
        last_id = 0
        while True:
            # Check if client disconnected
            if await request.is_disconnected():
                break
            
            # Get new events
            events = ctx.events.get_events(since_id=last_id)
            
            for event in events:
                data = json.dumps({
                    "id": event["id"],
                    "type": event["type"],
                    "timestamp": event["timestamp"],
                    "data": event.get("data", {}),
                    "node_id": event.get("node_id")
                }, ensure_ascii=False)
                
                yield f"id: {event['id']}\nevent: {event['type']}\ndata: {data}\n\n"
                last_id = event["id"]
            
            # Wait before polling again
            await asyncio.sleep(1)
    
    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"  # Disable nginx buffering
        }
    )
