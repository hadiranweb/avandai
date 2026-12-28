"""
Scoped Chat Engine v2 — Full LLM Integration (P3).

This is the main entry point for scoped chat sessions.
It integrates:
- LLM Provider (Anthropic/Mock)
- Tool Parser
- Session Manager
- Scoped Tools
- Agent Router
- Context Builder

Flow:
  User message → Build context → LLM decides → Execute tools → Loop or respond
"""

import json
import os
from pathlib import Path
from typing import Optional
from datetime import datetime, timezone

from ..llm.provider import LLMProvider, MockProvider, AnthropicProvider, create_provider, ToolDefinition, ToolCall, LLMResponse
from ..llm.tool_parser import ToolParser, execute_tool_call
from .tools import ScopedChatTools
from .agent_router import AgentRouter
from .context_builder import ContextBuilder
from .session import SessionManager, SessionState


class ScopedChatEngineV2:
    """
    Full LLM-integrated scoped chat engine.
    
    Usage:
        engine = ScopedChatEngineV2(repo, registry_path, provider=provider)
        result = engine.chat("CHR_01", "How can I improve this character?")
    """
    
    def __init__(self, repo, patch_engine, rbac, locking, impact_analyzer,
                 event_bus, manifest_builder, type_registry,
                 agent_router: AgentRouter = None,
                 context_builder: ContextBuilder = None,
                 session_manager: SessionManager = None,
                 llm_provider: LLMProvider = None,
                 sessions_dir: str = None,
                 max_iterations: int = 10):
        """
        Initialize the chat engine.
        
        Args:
            repo: FileRepository instance
            patch_engine: PatchEngine instance
            rbac: RBAC instance
            locking: LockingEngine instance
            impact_analyzer: ImpactAnalyzer instance
            event_bus: EventBus instance
            manifest_builder: build_manifest function
            type_registry: Type registry dict
            agent_router: AgentRouter instance (auto-created if None)
            context_builder: ContextBuilder instance (auto-created if None)
            session_manager: SessionManager instance (auto-created if None)
            llm_provider: LLM provider (auto-created if None)
            sessions_dir: Directory for session persistence
            max_iterations: Max tool call iterations per turn
        """
        self.repo = repo
        self.patch_engine = patch_engine
        self.rbac = rbac
        self.locking = locking
        self.impact = impact_analyzer
        self.events = event_bus
        self.manifest_builder = manifest_builder
        self.registry = type_registry
        self.max_iterations = max_iterations
        
        # Auto-create components
        self.agent_router = agent_router or AgentRouter(
            str(Path(__file__).parent.parent.parent / "assets" / "type_registry.json")
        )
        self.context_builder = context_builder or ContextBuilder(repo, type_registry)
        self.session_manager = session_manager or SessionManager(
            sessions_dir=sessions_dir or str(Path(__file__).parent.parent.parent / "_runs" / "chat")
        )
        
        # LLM Provider
        if llm_provider:
            self.llm = llm_provider
        else:
            self.llm = create_provider("auto")
        
        # Load system prompts
        self.prompts_dir = Path(__file__).parent.parent.parent / "assets" / "prompts"
        self._load_prompts()
    
    def _load_prompts(self):
        """Load agent-specific system prompts."""
        self.prompts = {}
        
        # Load base prompt
        base_path = self.prompts_dir / "base_prompt.md"
        if base_path.exists():
            self.prompts["base"] = base_path.read_text(encoding="utf-8")
        
        # Load agent-specific prompts
        if self.prompts_dir.exists():
            for prompt_file in self.prompts_dir.glob("*.md"):
                if prompt_file.name != "base_prompt.md":
                    agent_name = prompt_file.stem
                    self.prompts[agent_name] = prompt_file.read_text(encoding="utf-8")
    
    def _build_system_prompt(self, agent_type: str, context_text: str) -> str:
        """Build the full system prompt for an agent."""
        parts = []
        
        # Base prompt
        if "base" in self.prompts:
            parts.append(self.prompts["base"])
        
        # Agent-specific prompt
        if agent_type in self.prompts:
            parts.append(self.prompts[agent_type])
        else:
            parts.append(f"You are the **{agent_type}** agent. Specialize in nodes of your assigned type.")
        
        # Context
        parts.append(f"\n## Current Context\n{context_text}")
        
        return "\n\n".join(parts)
    
    def _get_tool_definitions(self, agent_type: str, focused_node_id: str) -> list:
        """Get tool definitions for the LLM."""
        scoped_tools = ScopedChatTools(
            repo=self.repo,
            patch_engine=self.patch_engine,
            rbac=self.rbac,
            locking=self.locking,
            impact_analyzer=self.impact,
            event_bus=self.events,
            manifest_builder=self.manifest_builder,
            type_registry=self.registry,
            agent_type=agent_type,
            focused_node_id=focused_node_id
        )
        
        raw_defs = scoped_tools.get_tool_definitions()
        return [
            ToolDefinition(
                name=d["name"],
                description=d["description"],
                parameters=d["parameters"]
            )
            for d in raw_defs
        ]
    
    def _get_tool_map(self, agent_type: str, focused_node_id: str) -> dict:
        """Get callable tool functions."""
        scoped_tools = ScopedChatTools(
            repo=self.repo,
            patch_engine=self.patch_engine,
            rbac=self.rbac,
            locking=self.locking,
            impact_analyzer=self.impact,
            event_bus=self.events,
            manifest_builder=self.manifest_builder,
            type_registry=self.registry,
            agent_type=agent_type,
            focused_node_id=focused_node_id
        )
        
        return {
            "read_node": scoped_tools.read_node,
            "list_children": scoped_tools.list_children,
            "propose_patch": scoped_tools.propose_patch,
            "validate_patch": scoped_tools.validate_patch,
            "mark_node": scoped_tools.mark_node,
            "get_manifest": scoped_tools.get_manifest,
        }
    
    def chat(self, node_id: str, user_message: str,
             agent_type: str = None, session_id: str = None) -> dict:
        """
        Process a user message in a scoped chat session.
        
        Args:
            node_id: The focused node ID
            user_message: User's message
            agent_type: Override agent type (auto-detected if None)
            session_id: Existing session to continue (creates new if None)
        
        Returns:
            dict with: response, agent_type, session_id, tool_calls, pending_patches
        """
        # Determine agent type
        node = self.repo.load(node_id)
        if not node:
            return {"error": f"Node '{node_id}' not found"}
        
        if not agent_type:
            agent_type = self.agent_router.route(node["type"])
            if not agent_type:
                agent_type = f"{node['type']}_agent"
        
        # Get or create session
        if session_id:
            session = self.session_manager.get_session(session_id)
            if not session:
                return {"error": f"Session '{session_id}' not found"}
        else:
            session = self.session_manager.create_session(node_id, agent_type)
            session_id = session.session_id
        
        # Build context
        context = self.context_builder.build_context(node_id)
        context_text = self.context_builder.format_for_llm(context)
        
        # Get tools
        tool_defs = self._get_tool_definitions(agent_type, node_id)
        tool_map = self._get_tool_map(agent_type, node_id)
        tool_parser = ToolParser(tool_defs)
        
        # Build system prompt
        system_prompt = self._build_system_prompt(agent_type, context_text)
        system_prompt += "\n\n" + tool_parser.format_tool_call_instruction()
        
        # Add user message to session
        self.session_manager.add_message(session_id, "user", user_message)
        
        # Get conversation history
        history = self.session_manager.get_context_messages(session_id)
        
        # LLM loop
        iteration = 0
        tool_calls_made = []
        final_response = ""
        
        while iteration < self.max_iterations:
            iteration += 1
            
            # Call LLM
            try:
                llm_response = self.llm.chat(
                    messages=history,
                    tools=tool_defs,
                    system_prompt=system_prompt
                )
            except Exception as e:
                error_msg = f"LLM error: {e}"
                self.session_manager.add_message(session_id, "assistant", error_msg)
                return {
                    "error": error_msg,
                    "session_id": session_id,
                    "agent_type": agent_type,
                    "iterations": iteration
                }
            
            # Check if LLM wants to use a tool
            if llm_response.has_tool_calls:
                # Execute each tool call
                for tool_call in llm_response.tool_calls:
                    # Validate
                    is_valid, error = tool_parser.validate_tool_call(tool_call)
                    if not is_valid:
                        result = {"error": error}
                    else:
                        # Execute
                        result = execute_tool_call(tool_call, tool_map)
                    
                    tool_calls_made.append({
                        "tool": tool_call.name,
                        "arguments": tool_call.arguments,
                        "result": result
                    })
                    
                    # Track pending patches
                    if tool_call.name == "propose_patch" and result.get("status") == "pending":
                        self.session_manager.add_pending_patch(
                            session_id,
                            node_id=tool_call.arguments.get("node_id", node_id),
                            patch=tool_call.arguments.get("patch", []),
                            reasoning=tool_call.arguments.get("reasoning", ""),
                            agent_type=agent_type,
                            validation_result=result
                        )
                    
                    # Add tool result to history
                    self.session_manager.add_message(
                        session_id, "tool",
                        json.dumps(result, ensure_ascii=False, default=str),
                        tool_call_id=tool_call.id
                    )
                    
                    # Add to LLM history
                    history.append({"role": "assistant", "content": llm_response.text})
                    history.append({
                        "role": "user",
                        "content": f"Tool result for {tool_call.name}:\n{json.dumps(result, ensure_ascii=False, default=str)}\n\nContinue or respond to the user."
                    })
            else:
                # LLM responded with text only — end of turn
                final_response = llm_response.text
                self.session_manager.add_message(session_id, "assistant", final_response)
                break
        
        if iteration >= self.max_iterations:
            final_response = final_response or "Maximum iterations reached. Please review pending changes."
            self.session_manager.add_message(session_id, "assistant", final_response)
        
        # Build response
        session = self.session_manager.get_session(session_id)
        
        return {
            "response": final_response,
            "session_id": session_id,
            "agent_type": agent_type,
            "focused_node": node_id,
            "iterations": iteration,
            "tool_calls": tool_calls_made,
            "pending_patches": [p.to_dict() for p in session.pending_patches],
            "usage": llm_response.usage if 'llm_response' in dir() else {}
        }
    
    def commit_all(self, session_id: str) -> list:
        """
        Commit all pending patches in a session.
        
        Args:
            session_id: Session with pending patches
        
        Returns:
            List of commit results
        """
        session = self.session_manager.get_session(session_id)
        if not session:
            return [{"error": f"Session '{session_id}' not found"}]
        
        results = []
        
        for pending in session.pending_patches:
            node = self.repo.load(pending.node_id)
            if not node:
                results.append({"node_id": pending.node_id, "error": "node not found"})
                continue
            
            try:
                new_node = self.patch_engine.apply_and_validate(
                    node, pending.patch, pending.agent_type
                )
                self.repo.save(new_node)
                
                self.events.emit("node.patched", {
                    "id": pending.node_id,
                    "patch": pending.patch,
                    "by": pending.agent_type,
                    "reasoning": pending.reasoning
                }, node_id=pending.node_id)
                
                # Mark downstream stale
                impact = self.impact.find_impacted(pending.node_id)
                modified = self.impact.mark_stale(impact)
                for stale_id in modified:
                    stale_node = self.repo.load(stale_id)
                    if stale_node:
                        self.repo.save(stale_node)
                
                results.append({
                    "node_id": pending.node_id,
                    "status": "committed",
                    "new_rev": new_node["rev"],
                    "impacted": len(modified)
                })
                
            except Exception as e:
                results.append({"node_id": pending.node_id, "error": str(e)})
        
        # Clear pending patches
        self.session_manager.clear_pending_patches(session_id)
        
        return results
    
    def discard_all(self, session_id: str) -> int:
        """Discard all pending patches in a session."""
        return self.session_manager.clear_pending_patches(session_id)
    
    def list_sessions(self) -> list:
        """List all active sessions."""
        return self.session_manager.list_sessions()
