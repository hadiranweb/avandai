"""
Agent Router: Maps node_type to agent_type based on type_registry.

Responsible for:
- Determining which agent handles a given node type
- Loading agent-specific system prompts
- Validating agent capabilities
"""

from typing import Optional
from pathlib import Path
import json


class AgentRouter:
    """Routes nodes to appropriate agents based on type_registry."""
    
    def __init__(self, type_registry_path: str):
        with open(type_registry_path) as f:
            self.registry = json.load(f)
        
        self._build_routing_table()
        self._load_prompts()
    
    def _build_routing_table(self):
        """Build node_type → agent_type mapping."""
        self.routing = {}
        self.agent_capabilities = {}
        
        for type_name, type_def in self.registry.get("types", {}).items():
            agents = type_def.get("agents", [])
            write_scope = type_def.get("write_scope", [])
            if agents:
                # Primary agent is first in list
                self.routing[type_name] = agents[0]
                for agent in agents:
                    if agent not in self.agent_capabilities:
                        self.agent_capabilities[agent] = {
                            "node_types": [],
                            "write_scope": []
                        }
                    self.agent_capabilities[agent]["node_types"].append(type_name)
                    # Merge write scopes
                    for scope_path in write_scope:
                        if scope_path not in self.agent_capabilities[agent]["write_scope"]:
                            self.agent_capabilities[agent]["write_scope"].append(scope_path)
    
    def _load_prompts(self):
        """Load agent-specific system prompts."""
        self.prompts = {}
        prompts_dir = Path(__file__).parent.parent.parent / "assets" / "prompts"
        
        if prompts_dir.exists():
            for prompt_file in prompts_dir.glob("*.md"):
                agent_name = prompt_file.stem
                with open(prompt_file) as f:
                    self.prompts[agent_name] = f.read()
    
    def route(self, node_type: str) -> Optional[str]:
        """Get agent_type for a given node_type."""
        return self.routing.get(node_type)
    
    def get_agent_capabilities(self, agent_type: str) -> dict:
        """Get capabilities (node types, write scope) for an agent."""
        return self.agent_capabilities.get(agent_type, {})
    
    def get_system_prompt(self, agent_type: str) -> str:
        """Get system prompt for an agent."""
        if agent_type in self.prompts:
            return self.prompts[agent_type]
        
        # Fallback generic prompt
        capabilities = self.get_agent_capabilities(agent_type)
        node_types = ", ".join(capabilities.get("node_types", []))
        
        return f"""You are a specialized agent for node types: {node_types}.

Your responsibilities:
- Analyze and propose improvements to nodes within your expertise
- Use RFC 6902 JSON Patch to make changes
- Respect write scopes and locking rules
- Provide clear reasoning for all changes

Available tools:
- read_node: Load a node by ID
- list_children: List child nodes
- propose_patch: Propose a JSON Patch for a node
- validate_patch: Validate a patch before applying
- mark_node: Change node state (draft/approved/locked)
- get_manifest: Get graph overview

Always explain your reasoning before making changes."""
    
    def can_handle(self, agent_type: str, node_type: str) -> bool:
        """Check if an agent can handle a specific node type."""
        capabilities = self.get_agent_capabilities(agent_type)
        return node_type in capabilities.get("node_types", [])
