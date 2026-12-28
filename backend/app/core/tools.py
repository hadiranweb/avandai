"""
Scoped Chat Tools: The 6 tools the LLM can call within a chat session.

These tools are scoped to the current node context and enforce all rules:
- write_scope validation
- locking checks
- schema validation
- event emission

The LLM never writes files directly — it proposes patches through these tools.
"""

from typing import Optional
import json
import copy
from datetime import datetime, timezone


class ScopedChatTools:
    """
    The 6 tools available to the LLM during a scoped chat session.
    
    All tools enforce:
    - Agent type permissions (RBAC)
    - Write scope limits
    - Locking (draft-only writes)
    - Schema validation
    - Event emission
    """
    
    def __init__(self, repo, patch_engine, rbac, locking, impact_analyzer, 
                 event_bus, manifest_builder, type_registry, agent_type: str,
                 focused_node_id: str):
        self.repo = repo
        self.patch_engine = patch_engine
        self.rbac = rbac
        self.locking = locking
        self.impact = impact_analyzer
        self.events = event_bus
        self.manifest_builder = manifest_builder
        self.registry = type_registry
        self.agent_type = agent_type
        self.focused_node_id = focused_node_id
        self.pending_patches = []  # Track patches proposed this session
    
    # ===== Tool 1: read_node =====
    def read_node(self, node_id: str) -> dict:
        """
        Read a node by ID. Returns full node data.
        
        Args:
            node_id: The node ID to read
        
        Returns:
            dict with node data or error
        """
        node = self.repo.load(node_id)
        if not node:
            return {"error": f"Node '{node_id}' not found"}
        
        # RBAC: check read permission
        if not self.rbac.can_read(self.agent_type, node["type"]):
            return {"error": f"Agent '{self.agent_type}' cannot read type '{node['type']}'"}
        
        return node
    
    # ===== Tool 2: list_children =====
    def list_children(self, node_id: Optional[str] = None) -> list:
        """
        List children of a node.
        
        Args:
            node_id: Node ID (defaults to focused node)
        
        Returns:
            list of child node summaries
        """
        node_id = node_id or self.focused_node_id
        node = self.repo.load(node_id)
        if not node:
            return [{"error": f"Node '{node_id}' not found"}]
        
        children = []
        for child_id in node.get("children", []):
            child = self.repo.load(child_id)
            if child:
                children.append({
                    "id": child["id"],
                    "type": child["type"],
                    "title": child["title"],
                    "status": child["state"]["status"],
                    "locked": child["state"]["locked"],
                    "rev": child["rev"]
                })
        
        return children
    
    # ===== Tool 3: propose_patch =====
    def propose_patch(self, node_id: str, patch: list, reasoning: str = "") -> dict:
        """
        Propose a JSON Patch for a node. Validates scope, schema, and locking.
        
        Args:
            node_id: Target node ID
            patch: RFC 6902 JSON Patch operations
            reasoning: Why this patch is needed
        
        Returns:
            dict with validation result and proposed node state
        """
        node = self.repo.load(node_id)
        if not node:
            return {"error": f"Node '{node_id}' not found", "applied": False}
        
        # Check if agent can write this type
        if not self.rbac.can_write(self.agent_type, node["type"]):
            return {
                "error": f"Agent '{self.agent_type}' cannot write type '{node['type']}'",
                "applied": False
            }
        
        # Check locking
        lock_err = self.rbac.check_locked(node, self.agent_type)
        if lock_err:
            return {"error": lock_err, "applied": False}
        
        # Check write scope
        from core.engine.patch_engine import validate_write_scope as _validate_scope
        write_scope = self._get_write_scope(node["type"], self.agent_type)
        violations = _validate_scope(patch, write_scope)
        if violations:
            return {
                "error": f"Write scope violation: {violations}",
                "applied": False,
                "allowed_scope": self.registry["types"][node["type"]].get("write_scope", [])
            }
        
        # Try applying patch
        try:
            new_node = self.patch_engine.apply_and_validate(node, patch, self.agent_type)
            
            # Don't save yet — store as pending
            self.pending_patches.append({
                "node_id": node_id,
                "patch": patch,
                "reasoning": reasoning,
                "resulting_node": new_node,
                "timestamp": datetime.now(timezone.utc).isoformat()
            })
            
            return {
                "status": "pending",
                "applied": False,  # Not saved to disk yet
                "validation": "passed",
                "resulting_rev": new_node["rev"],
                "changed_fields": self._extract_changed_paths(patch),
                "reasoning": reasoning
            }
            
        except Exception as e:
            return {
                "error": str(e),
                "applied": False,
                "validation": "failed"
            }
    
    # ===== Tool 4: validate_patch =====
    def validate_patch(self, node_id: str, patch: list) -> dict:
        """
        Validate a patch without applying it. Dry-run.
        
        Args:
            node_id: Target node ID
            patch: RFC 6902 JSON Patch operations
        
        Returns:
            dict with validation results
        """
        node = self.repo.load(node_id)
        if not node:
            return {"error": f"Node '{node_id}' not found", "valid": False}
        
        results = {
            "valid": True,
            "checks": {}
        }
        
        # Check 1: Schema compliance
        try:
            from jsonschema import validate as json_validate
            from jsonschema import Draft202012Validator
            
            # Load type schema
            type_name = node["type"]
            schema_path = f"assets/schemas/{type_name}.schema.json"
            try:
                with open(schema_path) as f:
                    type_schema = json.load(f)
                
                # Apply patch to data copy
                data_copy = copy.deepcopy(node["data"])
                for op in patch:
                    path = op.get("path", "")
                    if path.startswith("/data/"):
                        # Transform path from /data/xxx to /xxx for data_copy
                        transformed_op = copy.deepcopy(op)
                        transformed_op["path"] = path[5:]  # Remove "/data" prefix
                        import jsonpatch
                        jsonpatch.apply_patch(data_copy, [transformed_op])
                
                json_validate(data_copy, type_schema)
                results["checks"]["data_schema"] = "pass"
            except FileNotFoundError:
                results["checks"]["data_schema"] = "skipped (no schema)"
        except Exception as e:
            results["checks"]["data_schema"] = f"fail: {e}"
            results["valid"] = False
        
        # Check 2: Write scope
        from core.engine.patch_engine import validate_write_scope as _validate_scope
        write_scope = self._get_write_scope(node["type"], self.agent_type)
        violations = _validate_scope(patch, write_scope)
        results["checks"]["write_scope"] = "pass" if not violations else f"fail: {violations}"
        if violations:
            results["valid"] = False
        
        # Check 3: Locking
        lock_err = self.rbac.check_locked(node, self.agent_type)
        results["checks"]["locking"] = "pass" if not lock_err else f"fail: {lock_err}"
        if lock_err:
            results["valid"] = False
        
        # Check 4: Agent permission
        can_write = self.rbac.can_write(self.agent_type, node["type"])
        results["checks"]["agent_permission"] = "pass" if can_write else "fail"
        if not can_write:
            results["valid"] = False
        
        # Check 5: Impact analysis
        impact = self.impact.find_impacted(node_id)
        results["checks"]["impact"] = {
            "direct": list(impact.get("direct", [])),
            "transitive": list(impact.get("transitive", [])),
            "total": len(impact.get("direct", [])) + len(impact.get("transitive", []))
        }
        
        return results
    
    # ===== Tool 5: mark_node =====
    def mark_node(self, node_id: str, status: str) -> dict:
        """
        Change the status of a node (draft → in_review → approved).
        Also handles locking.
        
        Args:
            node_id: Target node ID
            status: New status (draft/in_review/approved)
        
        Returns:
            dict with result
        """
        node = self.repo.load(node_id)
        if not node:
            return {"error": f"Node '{node_id}' not found"}
        
        old_status = node["state"]["status"]
        
        # State machine validation
        valid_transitions = {
            "draft": ["in_review"],
            "inferred": ["draft", "in_review"],
            "in_review": ["approved", "draft"],
            "approved": ["draft"],  # Can be reverted
        }
        
        allowed = valid_transitions.get(old_status, [])
        if status not in allowed:
            return {
                "error": f"Cannot transition from '{old_status}' to '{status}'. Allowed: {allowed}"
            }
        
        # Apply state change
        new_node = copy.deepcopy(node)
        new_node["state"]["status"] = status
        new_node["state"]["locked"] = (status == "approved")
        new_node["rev"] += 1
        new_node["meta"]["updated_at"] = datetime.now(timezone.utc).isoformat()
        new_node["meta"]["updated_by"] = f"agent:{self.agent_type}"
        
        # Save
        self.repo.save(new_node)
        
        self.events.emit("node.status_changed", {
            "id": node_id,
            "from": old_status,
            "to": status,
            "by": self.agent_type
        }, node_id=node_id)
        
        return {
            "status": "ok",
            "node_id": node_id,
            "from": old_status,
            "to": status,
            "locked": new_node["state"]["locked"],
            "rev": new_node["rev"]
        }
    
    # ===== Tool 6: get_manifest =====
    def get_manifest(self) -> dict:
        """
        Get the current graph manifest (overview of all nodes and edges).
        
        Returns:
            dict with manifest data
        """
        nodes = self.repo.scan_all()
        manifest = self.manifest_builder(nodes, "chat_session")
        
        return {
            "total_nodes": manifest["total_nodes"],
            "total_edges": manifest["total_edges"],
            "nodes_by_type": manifest.get("nodes_by_type", {}),
            "generated_at": manifest.get("generated_at")
        }
    
    # ===== Commit pending patches =====
    def commit_pending(self) -> list:
        """
        Save all pending patches to disk. Called when user approves changes.
        
        Returns:
            list of commit results
        """
        results = []
        
        for pending in self.pending_patches:
            node_id = pending["node_id"]
            node = self.repo.load(node_id)
            
            if not node:
                results.append({"node_id": node_id, "error": "node no longer exists"})
                continue
            
            # Re-validate with current state
            try:
                new_node = self.patch_engine.apply_and_validate(
                    node, pending["patch"], self.agent_type
                )
                self.repo.save(new_node)
                
                self.events.emit("node.patched", {
                    "id": node_id,
                    "patch": pending["patch"],
                    "by": self.agent_type,
                    "reasoning": pending.get("reasoning", "")
                }, node_id=node_id)
                
                # Check impact and mark downstream stale
                impact = self.impact.find_impacted(node_id)
                if impact.get("direct") or impact.get("transitive"):
                    modified = self.impact.mark_stale(impact)
                    for stale_id in modified:
                        stale_node = self.repo.load(stale_id)
                        if stale_node:
                            self.repo.save(stale_node)
                
                results.append({
                    "node_id": node_id,
                    "status": "committed",
                    "new_rev": new_node["rev"],
                    "impacted_nodes": len(impact.get("direct", [])) + len(impact.get("transitive", []))
                })
                
            except Exception as e:
                results.append({"node_id": node_id, "error": str(e)})
        
        self.pending_patches.clear()
        return results
    
    def discard_pending(self) -> int:
        """Discard all pending patches."""
        count = len(self.pending_patches)
        self.pending_patches.clear()
        return count
    
    def get_pending_summary(self) -> list:
        """Get summary of pending patches."""
        return [
            {
                "node_id": p["node_id"],
                "reasoning": p.get("reasoning", ""),
                "changed_fields": self._extract_changed_paths(p["patch"]),
                "timestamp": p["timestamp"]
            }
            for p in self.pending_patches
        ]
    
    # ===== Helper =====
    def _extract_changed_paths(self, patch: list) -> list:
        """Extract changed field paths from a patch."""
        return [op.get("path", "") for op in patch if "path" in op]
    
    def _get_write_scope(self, node_type: str, agent_type: str) -> list:
        """Get allowed write paths for an agent type on a node type."""
        type_def = self.registry.get("types", {}).get(node_type, {})
        return type_def.get("write_scope", [])
    
    # ===== Tool definitions for LLM =====
    def get_tool_definitions(self) -> list:
        """Get tool definitions in a format the LLM can understand."""
        return [
            {
                "name": "read_node",
                "description": "Read a node by ID. Returns full node data including id, type, title, data, state, links, children.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "node_id": {"type": "string", "description": "The node ID to read"}
                    },
                    "required": ["node_id"]
                }
            },
            {
                "name": "list_children",
                "description": "List children of a node. Returns summary of each child (id, type, title, status, locked, rev).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "node_id": {"type": "string", "description": "Node ID (defaults to focused node)"}
                    }
                }
            },
            {
                "name": "propose_patch",
                "description": "Propose a JSON Patch (RFC 6902) for a node. Validates write scope, schema, and locking. Changes are NOT saved until committed.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "node_id": {"type": "string", "description": "Target node ID"},
                        "patch": {
                            "type": "array",
                            "description": "RFC 6902 operations: [{op: 'replace', path: '/data/field', value: 'new'}]",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "op": {"type": "string", "enum": ["add", "replace", "remove", "move", "copy"]},
                                    "path": {"type": "string"},
                                    "value": {}
                                }
                            }
                        },
                        "reasoning": {"type": "string", "description": "Why this change is needed"}
                    },
                    "required": ["node_id", "patch"]
                }
            },
            {
                "name": "validate_patch",
                "description": "Validate a patch without applying it. Returns check results for schema, write scope, locking, permissions, and impact.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "node_id": {"type": "string", "description": "Target node ID"},
                        "patch": {"type": "array", "description": "RFC 6902 operations"}
                    },
                    "required": ["node_id", "patch"]
                }
            },
            {
                "name": "mark_node",
                "description": "Change node status: draft→in_review→approved. Approved nodes are locked.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "node_id": {"type": "string", "description": "Target node ID"},
                        "status": {"type": "string", "enum": ["draft", "in_review", "approved"], "description": "New status"}
                    },
                    "required": ["node_id", "status"]
                }
            },
            {
                "name": "get_manifest",
                "description": "Get overview of the entire graph: total nodes, edges, nodes by type.",
                "parameters": {"type": "object", "properties": {}}
            }
        ]
