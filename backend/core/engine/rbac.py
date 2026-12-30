"""
rbac.py — Role-Based Access Control for agents.

Each agent type has read/write scopes defined in type_registry.
"""


class RBAC:
    def __init__(self, type_registry: dict):
        self.registry = type_registry
        # Build agent registry from per-type agents fields
        self.agents = {}
        for type_name, type_def in type_registry.get("types", {}).items():
            for agent in type_def.get("agents", []):
                if agent not in self.agents:
                    self.agents[agent] = {"read": [], "write": []}
                self.agents[agent]["write"].append(type_name)
                self.agents[agent]["read"].append(type_name)
        # Also merge with explicit agent_registry if present
        for agent_name, agent_def in type_registry.get("agent_registry", {}).items():
            if agent_name not in self.agents:
                self.agents[agent_name] = {"read": [], "write": []}
            self.agents[agent_name].update(agent_def)

    def can_read(self, agent_type: str, node_type: str) -> bool:
        agent_def = self.agents.get(agent_type, {})
        read_scope = agent_def.get("read", [])
        return "*" in read_scope or node_type in read_scope

    def can_write(self, agent_type: str, node_type: str) -> bool:
        # The user is not bound to an agent write scope (T3 decision).
        # Locks and approval are still enforced by check_locked().
        if agent_type == "user":
            return True
        agent_def = self.agents.get(agent_type, {})
        write_scope = agent_def.get("write", [])
        return node_type in write_scope

    def can_create_child(self, agent_type: str, parent_type: str, child_type: str) -> bool:
        if not self.can_write(agent_type, child_type):
            return False
        type_def = self.registry.get("types", {}).get(parent_type, {})
        allowed = type_def.get("allowed_children", [])
        return child_type in allowed

    def can_add_link(self, agent_type: str, node_type: str, rel: str) -> bool:
        type_def = self.registry.get("types", {}).get(node_type, {})
        allowed_links = type_def.get("allowed_links", {})
        return rel in allowed_links

    def get_write_scope(self, agent_type: str, node_type: str) -> list[str]:
        type_def = self.registry.get("types", {}).get(node_type, {})
        return type_def.get("write_scope", [])

    def check_locked(self, node: dict, agent_type: str) -> str | None:
        """Returns error message if node is locked/inapproved for this agent."""
        state = node.get("state", {})
        if state.get("locked", False):
            return f"Node {node['id']} is locked. Only user can modify."
        status = state.get("status", "draft")
        if status in ("approved", "locked") and agent_type != "user":
            return f"Node {node['id']} is {status}. Agent '{agent_type}' cannot modify."
        return None
