"""
Scoped Chat Engine: LangGraph-based state machine for node-focused conversations.

Flow:
  INIT → DECIDE → USE_TOOL → OBSERVE → DECIDE (loop until LLM responds)

The LLM can:
1. Answer directly (no tool call)
2. Call one of 6 tools
3. Propose changes (pending until user commits)

The engine enforces:
- Agent routing (node_type → agent_type)
- Minimal context (scoped data only)
- Write scope validation
- Locking enforcement
- Event emission
"""

from typing import Optional, Annotated
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import copy

from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langchain_core.messages import HumanMessage, AIMessage, SystemMessage, ToolMessage

from .tools import ScopedChatTools


@dataclass
class ChatState:
    """State for the scoped chat session."""
    messages: Annotated[list, add_messages]
    context: dict = field(default_factory=dict)
    agent_type: str = ""
    focused_node_id: str = ""
    pending_patches: list = field(default_factory=list)
    tool_results: list = field(default_factory=list)
    iteration: int = 0
    max_iterations: int = 10
    should_end: bool = False


class ScopedChatEngine:
    """
    LangGraph-based scoped chat engine.
    
    Usage:
        engine = ScopedChatEngine(repo, registry_path)
        response = engine.chat("CHR_01", "How can I improve this character?")
    """
    
    def __init__(self, repo, patch_engine, rbac, locking, impact_analyzer,
                 event_bus, manifest_builder, type_registry,
                 agent_router=None, context_builder=None):
        self.repo = repo
        self.patch_engine = patch_engine
        self.rbac = rbac
        self.locking = locking
        self.impact = impact_analyzer
        self.events = event_bus
        self.manifest_builder = manifest_builder
        self.registry = type_registry
        self.agent_router = agent_router
        self.context_builder = context_builder
        
        # Build the graph
        self.graph = self._build_graph()
    
    def _build_graph(self) -> StateGraph:
        """Build the LangGraph state machine."""
        
        graph = StateGraph(ChatState)
        
        # Add nodes
        graph.add_node("init", self._node_init)
        graph.add_node("decide", self._node_decide)
        graph.add_node("use_tool", self._node_use_tool)
        graph.add_node("observe", self._node_observe)
        
        # Add edges
        graph.set_entry_point("init")
        graph.add_edge("init", "decide")
        graph.add_edge("use_tool", "observe")
        graph.add_edge("observe", "decide")
        
        # Conditional edge: decide → use_tool or end
        graph.add_conditional_edges(
            "decide",
            self._route_decide,
            {
                "use_tool": "use_tool",
                "end": END
            }
        )
        
        return graph.compile()
    
    def _node_init(self, state: ChatState) -> dict:
        """Initialize context for the focused node."""
        if self.context_builder:
            context = self.context_builder.build_context(state.focused_node_id)
            return {"context": context}
        return {"context": {"target": self.repo.load(state.focused_node_id)}}
    
    def _node_decide(self, state: ChatState) -> dict:
        """
        LLM decides: respond directly or call a tool.
        Returns updated messages.
        """
        state.iteration += 1
        
        if state.iteration > state.max_iterations:
            return {
                "messages": [AIMessage(content="Maximum tool calls reached. Please review pending changes or start a new session.")],
                "should_end": True
            }
        
        # Build system prompt
        system_prompt = self._build_system_prompt(state)
        
        # Build tool definitions
        tools = self._get_tool_definitions(state.agent_type)
        tools_json = json.dumps(tools, ensure_ascii=False, indent=2)
        
        # Prepare messages for LLM
        messages = [SystemMessage(content=system_prompt)]
        
        # Add context as a system message
        context_text = self._format_context(state.context)
        messages.append(SystemMessage(content=f"## Node Context\n{context_text}"))
        
        # Add conversation history
        messages.extend(state.messages)
        
        # Add tool info
        messages.append(SystemMessage(content=f"\n## Available Tools\n{tools_json}\n\nTo use a tool, respond with a JSON object: {{\"tool\": \"tool_name\", \"args\": {{...}}}}\nTo respond directly, just write your message normally."))
        
        # In real deployment, this calls OpenAI/Anthropic. For now, we simulate.
        # The actual LLM call would be here.
        last_msg = state.messages[-1] if state.messages else None
        
        # Check if the user's message contains a tool call pattern
        if last_msg and isinstance(last_msg, HumanMessage):
            content = last_msg.content
            
            # Try to parse as tool call
            try:
                parsed = json.loads(content)
                if "tool" in parsed:
                    # This is a tool call
                    return {
                        "messages": [AIMessage(content=json.dumps(parsed))],
                        "tool_results": [{"tool": parsed["tool"], "args": parsed.get("args", {})}]
                    }
            except (json.JSONDecodeError, TypeError):
                pass
        
        # Direct response (no tool call)
        # In production, this would be the LLM response
        return {"should_end": True}
    
    def _node_use_tool(self, state: ChatState) -> dict:
        """Execute the chosen tool."""
        if not state.tool_results:
            return {"messages": [AIMessage(content="No tool call found.")]}
        
        tool_call = state.tool_results[-1]
        tool_name = tool_call["tool"]
        tool_args = tool_call.get("args", {})
        
        # Create scoped tools instance
        scoped_tools = ScopedChatTools(
            repo=self.repo,
            patch_engine=self.patch_engine,
            rbac=self.rbac,
            locking=self.locking,
            impact_analyzer=self.impact,
            event_bus=self.events,
            manifest_builder=self.manifest_builder,
            type_registry=self.registry,
            agent_type=state.agent_type,
            focused_node_id=state.focused_node_id
        )
        
        # Execute tool
        tool_map = {
            "read_node": scoped_tools.read_node,
            "list_children": scoped_tools.list_children,
            "propose_patch": scoped_tools.propose_patch,
            "validate_patch": scoped_tools.validate_patch,
            "mark_node": scoped_tools.mark_node,
            "get_manifest": scoped_tools.get_manifest,
        }
        
        if tool_name not in tool_map:
            result = {"error": f"Unknown tool: {tool_name}"}
        else:
            try:
                result = tool_map[tool_name](**tool_args)
            except Exception as e:
                result = {"error": f"Tool execution failed: {e}"}
        
        return {
            "messages": [ToolMessage(content=json.dumps(result, ensure_ascii=False, default=str), tool_call_id=tool_name)],
            "tool_results": []  # Clear for next iteration
        }
    
    def _node_observe(self, state: ChatState) -> dict:
        """Process tool result and prepare for next decision."""
        # Tool results are already in messages from use_tool
        return {}
    
    def _route_decide(self, state: ChatState) -> str:
        """Route: continue to tool or end."""
        if state.should_end:
            return "end"
        if state.tool_results:
            return "use_tool"
        return "end"
    
    def _build_system_prompt(self, state: ChatState) -> str:
        """Build system prompt based on agent type and context."""
        if self.agent_router:
            base_prompt = self.agent_router.get_system_prompt(state.agent_type)
        else:
            base_prompt = f"You are a specialized agent (type: {state.agent_type}) for the production graph system."
        
        return f"""{base_prompt}

## Rules
1. You can only modify nodes you have write permission for (check write_scope in type_registry)
2. Locked/approved nodes are read-only
3. All changes must be RFC 6902 JSON Patches
4. Always explain your reasoning before proposing changes
5. When proposing patches, validate them first
6. Changes are pending until the user commits them
7. Be concise and focused — only work on the current node and its direct relationships

## Current Session
- Agent Type: {state.agent_type}
- Focused Node: {state.focused_node_id}
- Iteration: {state.iteration}/{state.max_iterations}
"""
    
    def _format_context(self, context: dict) -> str:
        """Format context for LLM consumption."""
        if not context or "error" in context:
            return "No context available."
        
        target = context.get("target", {})
        lines = [
            f"Target: {target.get('id', '?')} ({target.get('type', '?')})",
            f"Title: {target.get('title', '?')}",
            f"Status: {target.get('state', {}).get('status', '?')}",
            f"Locked: {target.get('state', {}).get('locked', False)}",
            f"Rev: {target.get('rev', 0)}",
        ]
        
        if context.get("parent"):
            p = context["parent"]
            lines.append(f"Parent: {p['id']} ({p['title']})")
        
        if context.get("children"):
            lines.append(f"Children ({len(context['children'])}):")
            for c in context["children"][:5]:
                lines.append(f"  - {c['id']}: {c['title']} [{c['state']['status']}]")
        
        if context.get("outgoing"):
            lines.append(f"Outgoing links ({len(context['outgoing'])}):")
            for o in context["outgoing"][:5]:
                n = o["node"]
                lines.append(f"  - {o['relation']} → {n['id']}: {n['title']}")
        
        if context.get("incoming"):
            lines.append(f"Incoming links ({len(context['incoming'])}):")
            for i in context["incoming"][:5]:
                n = i["node"]
                lines.append(f"  - {n['id']}: {n['title']} ({i['relation']})")
        
        return "\n".join(lines)
    
    def _get_tool_definitions(self, agent_type: str) -> list:
        """Get tool definitions."""
        scoped = ScopedChatTools(
            repo=self.repo,
            patch_engine=self.patch_engine,
            rbac=self.rbac,
            locking=self.locking,
            impact_analyzer=self.impact,
            event_bus=self.events,
            manifest_builder=self.manifest_builder,
            type_registry=self.registry,
            agent_type=agent_type,
            focused_node_id=""
        )
        return scoped.get_tool_definitions()
    
    def chat(self, node_id: str, user_message: str, agent_type: Optional[str] = None) -> dict:
        """
        Start or continue a scoped chat session.
        
        Args:
            node_id: The focused node ID
            user_message: User's message
            agent_type: Override agent type (auto-detected if not provided)
        
        Returns:
            dict with response, pending patches, and events
        """
        # Determine agent type
        node = self.repo.load(node_id)
        if not node:
            return {"error": f"Node '{node_id}' not found"}
        
        if not agent_type:
            if self.agent_router:
                agent_type = self.agent_router.route(node["type"])
            if not agent_type:
                agent_type = f"{node['type']}_agent"
        
        # Create scoped tools for committing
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
            focused_node_id=node_id
        )
        
        # Build initial state
        initial_state = ChatState(
            messages=[HumanMessage(content=user_message)],
            context={},
            agent_type=agent_type,
            focused_node_id=node_id,
            pending_patches=[],
            tool_results=[],
            iteration=0
        )
        
        # Run graph
        try:
            final_state = self.graph.invoke(initial_state)
        except Exception as e:
            return {"error": f"Chat engine error: {e}"}
        
        # Extract response
        response_messages = [m for m in final_state["messages"] if isinstance(m, AIMessage)]
        response = response_messages[-1].content if response_messages else "No response generated."
        
        return {
            "response": response,
            "agent_type": agent_type,
            "focused_node": node_id,
            "iterations": final_state["iteration"],
            "pending_patches": scoped_tools.get_pending_summary(),
            "events": self.events.get_events()
        }
    
    def commit_changes(self, node_id: str, agent_type: str) -> list:
        """Commit all pending patches for a session."""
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
            focused_node_id=node_id
        )
        return scoped_tools.commit_pending()
