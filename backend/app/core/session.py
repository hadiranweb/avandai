"""
Multi-turn Session Manager.

Manages conversation state across multiple turns:
- Message history
- Pending patches
- Context caching
- Session persistence
"""

import json
import os
import time
from pathlib import Path
from typing import Optional
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone


@dataclass
class Message:
    """A single message in the conversation."""
    role: str  # "user", "assistant", "tool"
    content: str
    timestamp: str = ""
    tool_call_id: str = ""  # For tool response messages
    metadata: dict = field(default_factory=dict)
    
    def __post_init__(self):
        if not self.timestamp:
            self.timestamp = datetime.now(timezone.utc).isoformat()
    
    def to_dict(self) -> dict:
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: dict) -> "Message":
        return cls(**data)


@dataclass
class PendingPatch:
    """A proposed patch awaiting user approval."""
    node_id: str
    patch: list
    reasoning: str
    agent_type: str
    timestamp: str = ""
    validation_result: dict = field(default_factory=dict)
    
    def __post_init__(self):
        if not self.timestamp:
            self.timestamp = datetime.now(timezone.utc).isoformat()
    
    def to_dict(self) -> dict:
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: dict) -> "PendingPatch":
        return cls(**data)


@dataclass
class SessionState:
    """Full session state."""
    session_id: str
    focused_node_id: str
    agent_type: str
    messages: list = field(default_factory=list)  # list[Message]
    pending_patches: list = field(default_factory=list)  # list[PendingPatch]
    created_at: str = ""
    last_active: str = ""
    metadata: dict = field(default_factory=dict)
    
    def __post_init__(self):
        now = datetime.now(timezone.utc).isoformat()
        if not self.created_at:
            self.created_at = now
        self.last_active = now


class SessionManager:
    """
    Manages multi-turn chat sessions.
    
    Features:
    - Message history with context windowing
    - Pending patch tracking
    - Session persistence (JSON file)
    - Context window management (keep recent N messages)
    """
    
    def __init__(self, sessions_dir: str = None, max_history: int = 50):
        """
        Initialize session manager.
        
        Args:
            sessions_dir: Directory to store session files
            max_history: Maximum messages to keep in active context
        """
        self.sessions_dir = Path(sessions_dir) if sessions_dir else None
        self.max_history = max_history
        self.sessions: dict[str, SessionState] = {}
        
        if self.sessions_dir:
            self.sessions_dir.mkdir(parents=True, exist_ok=True)
            self._load_all_sessions()
    
    def create_session(self, focused_node_id: str, agent_type: str,
                       session_id: str = None) -> SessionState:
        """
        Create a new chat session.
        
        Args:
            focused_node_id: The node this session focuses on
            agent_type: The agent type for this session
            session_id: Optional custom session ID
        
        Returns:
            New SessionState
        """
        if not session_id:
            session_id = f"session_{int(time.time())}_{focused_node_id}"
        
        session = SessionState(
            session_id=session_id,
            focused_node_id=focused_node_id,
            agent_type=agent_type
        )
        
        self.sessions[session_id] = session
        self._save_session(session)
        return session
    
    def get_session(self, session_id: str) -> Optional[SessionState]:
        """Get a session by ID."""
        return self.sessions.get(session_id)
    
    def add_message(self, session_id: str, role: str, content: str,
                    tool_call_id: str = "", metadata: dict = None) -> Message:
        """
        Add a message to a session.
        
        Args:
            session_id: Session to add message to
            role: "user", "assistant", or "tool"
            content: Message content
            tool_call_id: For tool responses
            metadata: Additional metadata
        
        Returns:
            The created Message
        """
        session = self.sessions.get(session_id)
        if not session:
            raise ValueError(f"Session '{session_id}' not found")
        
        msg = Message(
            role=role,
            content=content,
            tool_call_id=tool_call_id,
            metadata=metadata or {}
        )
        
        session.messages.append(msg)
        session.last_active = datetime.now(timezone.utc).isoformat()
        
        # Trim history if needed
        if len(session.messages) > self.max_history:
            session.messages = session.messages[-self.max_history:]
        
        self._save_session(session)
        return msg
    
    def add_pending_patch(self, session_id: str, node_id: str, patch: list,
                          reasoning: str, agent_type: str,
                          validation_result: dict = None) -> PendingPatch:
        """
        Add a pending patch to a session.
        
        Args:
            session_id: Session to add patch to
            node_id: Target node ID
            patch: RFC 6902 patch operations
            reasoning: Why this patch is needed
            agent_type: Agent proposing the patch
            validation_result: Pre-validation results
        
        Returns:
            The created PendingPatch
        """
        session = self.sessions.get(session_id)
        if not session:
            raise ValueError(f"Session '{session_id}' not found")
        
        pending = PendingPatch(
            node_id=node_id,
            patch=patch,
            reasoning=reasoning,
            agent_type=agent_type,
            validation_result=validation_result or {}
        )
        
        session.pending_patches.append(pending)
        session.last_active = datetime.now(timezone.utc).isoformat()
        
        self._save_session(session)
        return pending
    
    def clear_pending_patches(self, session_id: str) -> int:
        """Clear all pending patches for a session."""
        session = self.sessions.get(session_id)
        if not session:
            raise ValueError(f"Session '{session_id}' not found")
        
        count = len(session.pending_patches)
        session.pending_patches.clear()
        self._save_session(session)
        return count
    
    def get_context_messages(self, session_id: str, max_turns: int = 10) -> list:
        """
        Get messages formatted for LLM context.
        
        Args:
            session_id: Session to get messages from
            max_turns: Maximum recent turns to include
        
        Returns:
            List of {"role": str, "content": str} dicts
        """
        session = self.sessions.get(session_id)
        if not session:
            return []
        
        # Take last max_turns * 2 messages (user + assistant pairs)
        recent = session.messages[-(max_turns * 2):]
        
        return [
            {"role": msg.role, "content": msg.content}
            for msg in recent
            if msg.role in ("user", "assistant")
        ]
    
    def list_sessions(self) -> list:
        """List all active sessions."""
        return [
            {
                "session_id": s.session_id,
                "focused_node_id": s.focused_node_id,
                "agent_type": s.agent_type,
                "message_count": len(s.messages),
                "pending_count": len(s.pending_patches),
                "last_active": s.last_active
            }
            for s in self.sessions.values()
        ]
    
    def delete_session(self, session_id: str) -> bool:
        """Delete a session."""
        if session_id in self.sessions:
            del self.sessions[session_id]
            if self.sessions_dir:
                session_file = self.sessions_dir / f"{session_id}.json"
                if session_file.exists():
                    session_file.unlink()
            return True
        return False
    
    # ===== Persistence =====
    
    def _save_session(self, session: SessionState):
        """Save session to disk."""
        if not self.sessions_dir:
            return
        
        session_file = self.sessions_dir / f"{session.session_id}.json"
        data = {
            "session_id": session.session_id,
            "focused_node_id": session.focused_node_id,
            "agent_type": session.agent_type,
            "messages": [m.to_dict() for m in session.messages],
            "pending_patches": [p.to_dict() for p in session.pending_patches],
            "created_at": session.created_at,
            "last_active": session.last_active,
            "metadata": session.metadata
        }
        
        with open(session_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    
    def _load_all_sessions(self):
        """Load all sessions from disk."""
        if not self.sessions_dir or not self.sessions_dir.exists():
            return
        
        for session_file in self.sessions_dir.glob("session_*.json"):
            try:
                with open(session_file, encoding="utf-8") as f:
                    data = json.load(f)
                
                session = SessionState(
                    session_id=data["session_id"],
                    focused_node_id=data["focused_node_id"],
                    agent_type=data["agent_type"],
                    messages=[Message.from_dict(m) for m in data.get("messages", [])],
                    pending_patches=[PendingPatch.from_dict(p) for p in data.get("pending_patches", [])],
                    created_at=data.get("created_at", ""),
                    last_active=data.get("last_active", ""),
                    metadata=data.get("metadata", {})
                )
                self.sessions[session.session_id] = session
            except Exception as e:
                print(f"Warning: Could not load session {session_file}: {e}")
