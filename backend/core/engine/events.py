"""
events.py — Simple in-memory event bus for SSE streaming.

Events are appended to a list and can be consumed by SSE endpoints.
"""

import json
import time
from datetime import datetime, timezone
from typing import Optional
from collections import deque


class EventBus:
    """In-memory event bus. Supports SSE-style consumption."""

    def __init__(self, max_events: int = 1000):
        self.events = deque(maxlen=max_events)
        self._last_id = 0

    def emit(self, event_type: str, data: dict, node_id: str = None, project_id: str = None):
        """Emit an event."""
        self._last_id += 1
        event = {
            "id": self._last_id,
            "type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": data,
            "node_id": node_id,
            "project_id": project_id
        }
        self.events.append(event)
        return event

    def get_events(self, since_id: int = 0, event_type: str = None, node_id: str = None) -> list[dict]:
        """Get events since a given ID, optionally filtered."""
        result = []
        for event in self.events:
            if event["id"] <= since_id:
                continue
            if event_type and event["type"] != event_type:
                continue
            if node_id and event.get("node_id") != node_id:
                continue
            result.append(event)
        return result

    def sse_format(self, events: list[dict]) -> str:
        """Format events as SSE data stream."""
        lines = []
        for event in events:
            lines.append(f"id: {event['id']}")
            lines.append(f"event: {event['type']}")
            lines.append(f"data: {json.dumps(event['data'], ensure_ascii=False)}")
            lines.append("")
        return "\n".join(lines)

    def clear(self):
        self.events.clear()
